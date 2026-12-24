#!/usr/bin/env python3
"""Tests of files_read.py and of what the build reads from it: the files of
the source and the options they were compiled with. They need no Emscripten:
a script stands in for the compiler.

usage: python3 tools/build/test_files_read.py

SPDX-License-Identifier: MIT
"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
from build_core import compile_options, compiles_of, options_apart  # noqa: E402
from files_read import question  # noqa: E402

# Writes down how it was called. It refuses an option called -no-such, as a
# compiler does; asked for a list it gives one, or fails when -no-list says so.
COMPILER = '''#!/bin/sh
printf '%s\\n' "$*" >> "$CALLS"
for word in "$@"; do last="$word"; [ "$word" = -no-such ] && exit 1; done
if [ "$last" = -M ]; then
  case "$*" in *-no-list*) exit 1;; esac
  printf 'x.o: src/x.c \\\\\\n  inc\\\\ one/a.h /usr/include/stdio.h\\n'
fi
exit 0
'''


class Question(unittest.TestCase):
    def test_it_keeps_what_the_compile_reads_by_and_drops_what_it_writes(self):
        self.assertEqual(
            question(['clang', '-O3', '-flto', '-Iinc', '-DA="b c"', '-c', 'x.c', '-o', 'x.o']),
            ['clang', '-O3', '-flto', '-Iinc', '-DA="b c"', 'x.c', '-M'])

    def test_a_list_the_makefile_asks_for_is_left_to_the_compile(self):
        self.assertEqual(
            question(['clang', '-c', 'x.c', '-o', 'x.o', '-MMD', '-MP', '-MF', 'x.d', '-MTx.o', '-MQ', 'x.o']),
            ['clang', 'x.c', '-M'])

    def test_a_precompiled_header_is_not_written_again(self):
        self.assertEqual(
            question(['clang', '-Xclang', '-emit-pch', '-Xclang', '-include', '-Xclang', 'pch.hxx', '-x', 'c++-header',
                      '-opch.hxx.pch', '-c', 'pch.hxx.cxx']),
            ['clang', '-Xclang', '-include', '-Xclang', 'pch.hxx', '-x', 'c++-header', 'pch.hxx.cxx', '-M'])

    def test_where_the_compile_writes_is_dropped_however_it_is_said(self):
        for output in (['-o', 'x.o'], ['-ox.o'], ['-oout/x.o']):
            self.assertEqual(question(['clang', '-c', 'x.c', *output, '-objcmt-migrate-all']),
                             ['clang', 'x.c', '-objcmt-migrate-all', '-M'])

    def test_what_compiles_nothing_is_not_asked_about(self):
        for command in (['clang', '--version'], ['clang', '-E', 'x.c'], ['clang', 'x.o', '-o', 'x']):
            self.assertIsNone(question(command))


class Beside(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.tree = os.path.join(self.folder.name, 'tree')
        self.lists = os.path.join(self.tree, 'lists')
        for name in ('lists', 'part/src', 'part/inc one'):
            os.makedirs(os.path.join(self.tree, name))
        for name in ('part/src/x.c', 'part/inc one/a.h'):
            open(os.path.join(self.tree, name), 'w').close()
        self.compiler = os.path.join(self.folder.name, 'compiler')
        with open(self.compiler, 'w', encoding='utf-8') as handle:
            handle.write(COMPILER)
        os.chmod(self.compiler, 0o755)
        self.calls = os.path.join(self.folder.name, 'calls')

    def compile(self, *words):
        answer = subprocess.run(
            [os.path.join(HERE, 'files_read.py'), self.compiler] + list(words),
            cwd=os.path.join(self.tree, 'part'), env=dict(os.environ, CALLS=self.calls, RL_FILES_READ=self.lists))
        with open(self.calls, encoding='utf-8') as handle:
            return answer.returncode, handle.read().splitlines()

    def test_the_compile_runs_word_for_word_and_the_list_comes_after(self):
        status, calls = self.compile('-O3', '-c', 'src/x.c', '-o', 'x.o')
        self.assertEqual(status, 0)
        self.assertEqual(calls, ['-O3 -c src/x.c -o x.o', '-O3 src/x.c -M'])
        [(command, files)] = compiles_of(self.lists, self.tree)
        self.assertEqual(command[1:], ['-O3', '-c', 'src/x.c', '-o', 'x.o'])
        self.assertEqual(files, {'part/inc one/a.h', 'part/src/x.c'})

    def test_a_makefile_that_tries_an_option_gets_the_compilers_own_answer(self):
        self.assertEqual(self.compile('-flto', '-x', 'c', '-c', '/dev/null', '-o', '/dev/null')[0], 0)
        self.assertEqual(self.compile('-no-such', '-x', 'c', '-c', '/dev/null', '-o', '/dev/null')[0], 1)

    def test_a_list_that_cannot_be_had_changes_nothing(self):
        status, calls = self.compile('-no-list', '-c', 'src/x.c', '-o', 'x.o')
        self.assertEqual((status, len(calls)), (0, 2))
        [(_, files)] = compiles_of(self.lists, self.tree)
        self.assertIsNone(files)


class Options(unittest.TestCase):
    def test_the_words_that_shape_the_code_are_counted_and_a_test_of_the_compiler_is_not(self):
        compile = ['clang', '-Iinc', '-DA=-O1', '-Wall', '-O3', '-flto', '-mllvm', '-disable-lsr',
                   '-ffile-prefix-map=/work/tree=core', '-c', 'x.c', '-o', 'x.o']
        self.assertEqual(
            compile_options([(compile, {'x.c'}), (compile, {'y.c'}), (compile, set()), (compile, None)], '/work/tree'),
            {'-O3 -flto -mllvm -disable-lsr -ffile-prefix-map={tree}=core': 2})

    def test_an_option_that_is_left_out_is_said_and_one_more_file_is_not(self):
        self.assertEqual(options_apart({'-O3 -flto': 9, '-O3 -flto -msimd128': 1}, {'-O3 -flto': 10, '-O3 -flto -msimd128': 1}), [])
        self.assertEqual(options_apart({'-O3 -flto': 10}, {'-O3': 11}), ['-flto: 10 of 10 compiles, and now 0 of 11'])
        self.assertEqual(options_apart({'-O3': 10}, {'-O3': 4, '-O2': 6}),
                         ['-O2: 0 of 10 compiles, and now 6 of 10', '-O3: 10 of 10 compiles, and now 4 of 10'])


if __name__ == '__main__':
    unittest.main()
