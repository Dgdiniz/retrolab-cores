#!/usr/bin/env python3
"""Tests of the list of JavaScript a core brings (javascript_linked.py,
javascript.py) and of the names of what a module imports (build_core.py).
They need no Emscripten: a folder laid out as the compiler's stands in for
it. Node reads the one module they make.

usage: python3 tools/build/test_javascript.py

SPDX-License-Identifier: MIT
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import build_core  # noqa: E402
import javascript  # noqa: E402
import javascript_linked  # noqa: E402

# What the hook uses of the compiler, with the compiler's own names.
COMPILER = {
    'emcc.py': '''
import sys
from tools import extract_metadata, js_manipulation
from tools.response_file import substitute_response_files
from tools.settings import settings
words = substitute_response_files(sys.argv[1:])
if '-c' not in words:
    settings.JS_LIBRARIES.extend(['library_own.js'] + [words[i + 1] for i, word in enumerate(words) if word == '--js-library'])
    settings.PRE_JS_FILES.extend(words[i + 1] for i, word in enumerate(words) if word == '--pre-js')
    if '--preload-file' in words:
        js_manipulation.add_files_pre_js(settings.PRE_JS_FILES, 'the packed files')
    metadata = extract_metadata.extract_metadata('program.wasm')
    print('linked', len(metadata.em_asm_consts), len(settings.PRE_JS_FILES))
print(sys.argv)
''',
    'emar.py': 'import sys; print(sys.argv)',
    'src/library_own.js': 'the compiler\'s',
    'tools/__init__.py': '',
    'tools/cache.py': '''
import os
def get_path(name):
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), 'cache', name)
''',
    'tools/extract_metadata.py': '''
class Metadata:
    em_asm_consts = {2048: '{ second($0); }', 1024: '{ first(); }'}
    em_js_funcs = {'twice': '(int a)<::>{ return a * 2; }'}
def extract_metadata(filename):
    return Metadata()
''',
    'tools/js_manipulation.py': '''
def add_files_pre_js(scripts, code):
    scripts.insert(0, '/tmp/written-by-the-compiler.js')
''',
    'tools/response_file.py': '''
def substitute_response_files(words):
    return [each for word in words for each in (open(word[1:]).read().split() if word.startswith('@') else [word])]
''',
    'tools/settings.py': '''
class settings:
    JS_LIBRARIES, PRE_JS_FILES, POST_JS_FILES = [], [], []
''',
}


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = os.path.realpath(folder.name)

    def write(self, name, words):
        path = os.path.join(self.folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as handle:
            handle.write(words if isinstance(words, bytes) else words.encode())
        return path


class Link(Folder):
    def setUp(self):
        super().setUp()
        for name, words in COMPILER.items():
            self.write('emscripten/' + name, words)
        self.lists = os.path.join(self.folder, 'lists')
        os.makedirs(self.lists)
        self.source = os.path.join(self.folder, 'source')
        os.makedirs(self.source)

    def start(self, script, *words):
        """What the compiler's starter runs: EMSDK_PYTHON -E <script>.py <words>."""
        environment = javascript.watched(dict(os.environ, EMSDK_PYTHON=sys.executable), self.lists)
        path = os.path.join(self.folder, 'emscripten', script + '.py')
        result = subprocess.run([environment['EMSDK_PYTHON'], '-E', path] + list(words),
                                capture_output=True, text=True, env=environment, cwd=self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(repr([path] + list(words)), result.stdout)
        return result.stdout

    def test_a_link_runs_as_it_was_asked_and_writes_down_what_it_was_given(self):
        self.write('source/lib/calls.js', 'calls')
        self.write('source/words.rsp', '--pre-js before.js --extern-pre-js=outside.js --extern-post-js after.js')
        said = self.start('emcc', 'core.a', '@words.rsp', '--js-library', 'lib/calls.js', '--preload-file', 'a.bin', '-o', 'out/m.mjs')
        self.assertIn('linked 2 2', said)
        given = javascript.given_to(os.path.join(self.source, 'out', 'm.mjs'), self.lists)
        self.assertEqual(given['inline'], ['{ first(); }', '{ second($0); }'])
        self.assertEqual(given['functions'], {'twice': '(int a)<::>{ return a * 2; }'})
        self.assertEqual(given['libraries'], [os.path.join(self.folder, 'emscripten', 'src', 'library_own.js'),
                                              os.path.join(self.source, 'lib', 'calls.js')])
        self.assertEqual(given['scripts'], [os.path.join(self.source, name) for name in ('before.js', 'outside.js', 'after.js')])

    def test_a_compile_and_the_compilers_other_tools_write_nothing(self):
        self.start('emcc', '-c', 'a.c', '-o', 'a.o')
        self.start('emar', 'rcs', 'a.a', 'a.o')
        self.assertEqual(os.listdir(self.lists), [])

    def test_a_module_whose_link_left_no_list_stops_the_build(self):
        self.start('emcc', 'core.a', '-oother.mjs')
        javascript.given_to(os.path.join(self.source, 'other.mjs'), self.lists)
        with self.assertRaisesRegex(SystemExit, 'the link of m.mjs left no list'):
            javascript.given_to(os.path.join(self.source, 'm.mjs'), self.lists)

    def test_the_python_the_starter_would_have_run_is_the_one_that_runs(self):
        self.assertEqual(javascript.watched({}, 'x')['RL_PYTHON'], 'python3')
        self.assertEqual(javascript.watched({'EMSDK_PYTHON': '/a'}, 'x')['RL_PYTHON'], '/a')
        both = javascript.watched({'EMSDK_PYTHON': '/a', 'PYTHON': '/b'}, 'x')
        self.assertEqual((both['RL_PYTHON'], 'PYTHON' in both), ('/b', False))
        self.assertEqual(both['EMSDK_PYTHON'], os.path.realpath(javascript_linked.__file__))


HOST = '''
static void rebuild(void)
{
   /* What a context turned on. */
   EM_ASM({
      var context = GL.contexts[$0]; // the one in use
      GL.initExtensions(context);
   }, host.context);
}
EM_JS(int, rl_sum, (int a, int b), {
   return a + b; /* both */
});
'''


class Pieces(Folder):
    def given(self, **more):
        return {'inline': [], 'functions': {}, 'libraries': [], 'scripts': [],
                'compiler': [os.path.join(self.folder, 'emscripten'), os.path.join(self.folder, 'emscripten', 'cache')], **more}

    def pieces(self, given, beside=(), imports=()):
        self.write('host/src/rl_host.c', HOST)
        return javascript.pieces_of(given, os.path.join(self.folder, 'tree'), os.path.join(self.folder, 'host'), beside, imports)

    def test_each_is_told_by_its_kind_its_name_and_whose_it_is(self):
        calls = self.write('tree/src/calls.js', 'calls')
        before = self.write('tree/before.js', 'before')
        worker = self.write('tree/web/worker.js', 'worker')
        pieces = self.pieces(self.given(
            inline=['{ var context = GL.contexts[$0]; GL.initExtensions(context); }', '{ mine(); }', '{ mine(); }'],
            functions={'rl_sum': '(int a, int b)<::>{ return a + b; }', 'twice': '(int a)<::>{ return a * 2; }'},
            libraries=[self.write('emscripten/src/library_own.js', 'own'), self.write('host/src/rl_gl.js', 'gl'), calls,
                       self.write('emscripten/cache/ports/dawn/library_webgpu.js', 'port')],
            scripts=[before]), beside=[worker], imports=['_fd_write', '_emscripten_run_script_int', '_emscripten_run_scripts_of_mine'])
        self.assertEqual([(piece['kind'], piece.get('name'), piece['from']) for piece in pieces], [
            ('function', 'rl_sum', 'host'), ('function', 'twice', 'core'),
            ('inline', None, 'host'), ('inline', None, 'core'),
            ('library', 'src/rl_gl.js', 'host'), ('library', 'src/calls.js', 'core'), ('library', 'ports/dawn/library_webgpu.js', 'compiler'),
            ('script', 'before.js', 'core'), ('file', 'web/worker.js', 'core'), ('import', '_emscripten_run_script_int', 'core')])
        self.assertEqual(pieces[8]['sha256'], build_core.sha256_of(worker))
        self.assertEqual(pieces[3]['text'], '{ mine(); }')

    def test_a_piece_that_only_begins_like_one_of_the_hosts_is_the_cores(self):
        for text in ('{ var context = GL.contexts[$0]; }', '{ }', 'GL.initExtensions(context);'):
            self.assertEqual(self.pieces(self.given(inline=[text]))[0]['from'], 'core', text)
        self.assertEqual(self.pieces(self.given(functions={'rl_sum': '(int a, int b)<::>{ return a - b; }'}))[0]['from'], 'core')

    def test_a_script_from_outside_the_source_stops_the_build(self):
        with self.assertRaisesRegex(SystemExit, 'from outside the source'):
            self.pieces(self.given(scripts=[self.write('elsewhere.js', 'x')]))


class Manifest(Folder):
    def setUp(self):
        super().setUp()
        self.pieces = [
            {'kind': 'function', 'name': 'twice', 'sha256': 'aa', 'from': 'core', 'text': '(int a)<::>{ return a * 2; }'},
            {'kind': 'inline', 'sha256': 'bb', 'from': 'core', 'text': '{ mine(); }'},
            {'kind': 'inline', 'sha256': 'cc', 'from': 'host', 'text': '{ the_hosts(); }'},
            {'kind': 'import', 'name': '_emscripten_run_script', 'from': 'core'}]
        self.named = [
            {'kind': 'function', 'name': 'twice', 'sha256': 'aa', 'for': 'Doubles.'},
            {'kind': 'inline', 'sha256': 'bb', 'for': 'Mine.'},
            {'kind': 'import', 'name': '_emscripten_run_script', 'for': 'Opens a link.'}]

    def test_a_build_whose_pieces_were_all_read_goes_on_and_says_what_each_is_for(self):
        pieces, unread, gone = javascript.read_already(self.pieces, self.named)
        self.assertEqual((unread, gone), ([], []))
        self.assertEqual([piece.get('for') for piece in pieces], ['Doubles.', 'Mine.', None, 'Opens a link.'])

    def test_one_nobody_read_is_shown_as_the_manifest_takes_it(self):
        _, unread, gone = javascript.read_already(self.pieces, self.named[1:])
        self.assertEqual(gone, [])
        said = javascript.words_of(unread, gone)
        self.assertIn('  - kind: function\n    name: twice\n    sha256: aa\n    for:\n    # (int a)<::>{ return a * 2; }', said)
        self.assertNotIn('the_hosts', said)

    def test_one_that_changed_is_unread_and_its_old_entry_is_of_nothing(self):
        self.pieces[0]['sha256'] = 'a2'
        _, unread, gone = javascript.read_already(self.pieces, self.named)
        self.assertEqual(([piece['name'] for piece in unread], [entry['sha256'] for entry in gone]), (['twice'], ['aa']))
        self.assertIn('the manifest names JavaScript the core does not bring:\n  - function twice (aa)', javascript.words_of(unread, gone))

    def test_pieces_that_do_one_thing_are_one_entry_and_each_is_still_told_apart(self):
        self.pieces.append({'kind': 'inline', 'sha256': 'dd', 'from': 'core', 'text': '{ mine_too(); }'})
        self.named[1]['sha256'] = ['bb', 'dd', 'ee']
        pieces, unread, gone = javascript.read_already(self.pieces, self.named)
        self.assertEqual([pieces[1]['for'], pieces[4]['for']], ['Mine.', 'Mine.'])
        self.assertEqual((unread, [entry['sha256'] for entry in gone]), ([], ['ee']))

    def test_an_entry_says_what_its_piece_is_for(self):
        for entry in ({'kind': 'inline', 'sha256': 'bb'}, {'kind': 'inline', 'sha256': 'bb', 'for': ' '}, {'kind': 'other', 'for': 'x'}):
            with self.assertRaisesRegex(SystemExit, 'needs a kind'):
                javascript.read_already(self.pieces, [entry])


class Imports(Folder):
    # A module that imports two functions, as "a"."b" and "a"."c".
    WASM = bytes.fromhex('0061736d01000000' '010401600000' '020d02' '0161' '0162' '0000' '0161' '0163' '0000')

    def imports(self, script):
        return build_core.imports_of(self.write('m.wasm', self.WASM), self.write('m.mjs', script))

    def test_each_has_the_name_the_script_gives_it(self):
        self.assertEqual(self.imports('var wasmImports={c:___cxa_throw,b:invoke_vi,d:_unused};'), ['___cxa_throw', 'invoke_vi'])
        self.assertEqual(self.imports('function assign(){wasmImports = {"b":_fd_write,c}}'), ['_fd_write', 'c'])

    def test_a_script_that_does_not_say_stops_the_build(self):
        with self.assertRaisesRegex(SystemExit, 'imports as c'):
            self.imports('wasmImports={b:_fd_write}')
        with self.assertRaisesRegex(SystemExit, 'holds 0 tables'):
            self.imports('wasmImport={b:_fd_write}')

    def test_two_lists_differ_by_what_came_and_what_left(self):
        self.assertEqual(build_core.names_apart(['a', 'b', 'b'], ['b', 'a']), ['-b'])
        self.assertEqual(build_core.names_apart(['a', 'b'], ['b', 'c']), ['+c', '-a'])
        self.assertEqual(build_core.names_apart(['a'], ['a']), [])


if __name__ == '__main__':
    unittest.main()
