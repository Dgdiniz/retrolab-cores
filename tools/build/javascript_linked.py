#!/usr/bin/env python3
"""Runs emcc as it was asked to be run and, when it links a module, writes
down the JavaScript that link was given besides the compiler's own.

A program in C or C++ can carry JavaScript: a function whose body is
JavaScript (EM_JS), or a few lines of it in the middle of one (EM_ASM). The
compiler leaves the text in the program's data. As the module is linked it
takes the text out, writes it in the module's script, among its own, and
throws the data away: what comes out does not say which of its script came
from a core. A link may be given whole files of JavaScript too. This writes
down both, as the compiler itself finds them: the texts are what its own
function answers (tools/extract_metadata.py), and the files are those it is
about to read.

emcc is started by a small script, with the Python EMSDK_PYTHON names.
build_core.py names this file there while a module is linked, and says in
RL_JAVASCRIPT the folder the lists go to and in RL_PYTHON the Python emcc
would have been started with. The command is run word for word as it was
asked for: the module is the same, byte for byte, with this and without it.

SPDX-License-Identifier: MIT
"""
import hashlib
import json
import os
import runpy
import sys

# The options that name a file joined to the script after everything else of
# the link is done, which emcc keeps to itself until then.
JOINED_LAST = ('--extern-pre-js', '--extern-post-js')


def list_of(folder, module):
    """Where the list of one module's link is kept."""
    return os.path.join(folder, hashlib.sha256(os.path.realpath(module).encode()).hexdigest()[:16] + '.json')


def output_of(words):
    """The file a link writes, as its command says it."""
    for place, word in enumerate(words):
        if word == '-o':
            return ''.join(words[place + 1:place + 2])
        if word.startswith('-o') and not word.startswith('-obj'):
            return word[2:]
    return 'a.out.js'


def joined_last(words):
    """The files a command joins to the script at the very end, each said as two words or as option=file."""
    found = []
    for place, word in enumerate(words):
        option, joined, file = word.partition('=')
        if option in JOINED_LAST:
            found.append(file if joined else ''.join(words[place + 1:place + 2]))
    return found


def link(script, arguments):
    """Runs a script of the compiler's, writing down what it takes out of the
    program and the files it is given."""
    root = os.path.dirname(os.path.realpath(script))
    # As when Python itself is started with that script.
    sys.path[0] = root
    sys.argv = [script] + arguments
    from tools import cache, extract_metadata, js_manipulation
    from tools.response_file import substitute_response_files
    from tools.settings import settings
    words = substitute_response_files(arguments)
    take_out, pack_files = extract_metadata.extract_metadata, js_manipulation.add_files_pre_js
    its_own = set()

    def path_of(name):
        """A library of the compiler's may be named by its place among its sources."""
        if not os.path.isabs(name) and not os.path.exists(name):
            return os.path.join(root, 'src', name)
        return os.path.abspath(name)

    def pack_files_and_remember(scripts, code):
        """The compiler writes a script of its own for the files a module
        carries beside it, and puts it among those the link was given."""
        given = set(scripts)
        pack_files(scripts, code)
        its_own.update(set(scripts) - given)

    def take_out_and_write_down(filename):
        metadata = take_out(filename)
        output = output_of(words)
        joined = [name for name in list(settings.PRE_JS_FILES) + list(settings.POST_JS_FILES) if name not in its_own]
        with open(list_of(os.environ['RL_JAVASCRIPT'], output), 'w', encoding='utf-8') as file:
            json.dump({
                'module': os.path.realpath(output),
                'inline': [text for _, text in sorted(metadata.em_asm_consts.items())],
                'functions': metadata.em_js_funcs,
                'libraries': [path_of(name) for name in settings.JS_LIBRARIES],
                'scripts': [os.path.abspath(name) for name in joined + joined_last(words)],
                'compiler': [root, os.path.abspath(cache.get_path(''))],
            }, file)
        return metadata

    extract_metadata.extract_metadata = take_out_and_write_down
    js_manipulation.add_files_pre_js = pack_files_and_remember
    runpy.run_path(script, run_name='__main__')


def main():
    words = sys.argv[1:]
    if words[0] != '-E':
        link(words[0], words[1:])
        return
    # As the compiler's own starter calls it: python -E emcc.py <words>. What
    # links nothing goes on as if this were not here.
    script, arguments = words[1], words[2:]
    links = os.path.basename(script) in ('emcc.py', 'em++.py') and '-c' not in arguments
    python = os.environ['RL_PYTHON']
    os.execvp(python, [python, '-E'] + ([os.path.realpath(__file__)] if links else []) + [script] + arguments)


if __name__ == '__main__':
    main()
