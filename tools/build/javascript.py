#!/usr/bin/env python3
"""The JavaScript a core brings to its module, and what its manifest says of it.

WebAssembly alone reaches nothing of the page it runs in. JavaScript does: it
can read what the page shows and keeps, and speak to any address the page may.
A core can bring some, so a person reads every piece of it before a build is
used, and the core's manifest says so, with one entry for each:

    javascript:
      - kind: function
        name: its_name
        sha256: <of its text, as the compiler has it>
        for: What it does, in the words of whoever read it.

Pieces with no name that do one thing together, as a library's may, are one
entry whose sha256 is the list of theirs. The kinds, and what names a piece of
each:

  function  a function whose body is JavaScript (EM_JS): its own name;
  inline    a few lines in the middle of C or C++ (EM_ASM): they have none;
  library   a file of functions C and C++ call (--js-library): its path in the
            source;
  script    a file joined to the module's script as it is (--pre-js and the
            like): its path in the source;
  file      a script of its own beside the module: its path in the source;
  import    a function of the compiler's that runs, as JavaScript, a text or an
            address the program hands it as it goes (emscripten_run_script):
            its name, and no hash, since no list can hold what it would run.

A build that brings a piece the manifest does not name stops and shows it, and
so does one whose piece is not the one that was read, or whose manifest names
one the core brings no more. An update of a core meets it the same way. It is
a review and no fence: what a piece may do in the page is what the page lets
any script of its own do.

Two others bring some, which the report lists as theirs and no manifest names:
libretrolab's host, and the libraries the compiler fetches (its ports), which
change with the compiler alone. The compiler's own runtime is not listed.
"""
import glob
import hashlib
import json
import os
import re
import sys

from javascript_linked import list_of

HERE = os.path.dirname(os.path.abspath(__file__))
KINDS = ('function', 'inline', 'library', 'script', 'file', 'import')

RUNS_WHAT_IT_IS_HANDED = re.compile(
    r'_?emscripten_(run_script|run_script_int|run_script_string|async_run_script|async_load_script|create_worker)')


def watched(environment, lists):
    """The environment in which emcc writes down, in a folder, the JavaScript
    each of its links is given (javascript_linked.py). Its starter runs the
    Python PYTHON names, or EMSDK_PYTHON, or the one on the path."""
    found = dict(environment, EMSDK_PYTHON=os.path.join(HERE, 'javascript_linked.py'), RL_JAVASCRIPT=lists,
                 RL_PYTHON=environment.get('PYTHON') or environment.get('EMSDK_PYTHON') or 'python3')
    found.pop('PYTHON', None)
    return found


def given_to(module, lists):
    """What the link of a module was given, as it wrote it down."""
    path = list_of(lists, module)
    if not os.path.exists(path):
        raise SystemExit('the link of %s left no list of the JavaScript it was given' % os.path.basename(module))
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def inside(path, folder):
    """The path of a file in a folder; None when it is not in it."""
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return os.path.relpath(path, folder) if path.startswith(folder + os.sep) else None


def written_in(sources, text, name=None):
    """Whether C sources hold a piece of JavaScript. The compiler has it on one
    line, without the comments, so white space and comments do not count."""
    def bare(words):
        return re.escape(re.sub(r'\s+', '', words))
    if name:
        parameters, _, body = text.partition('<::>')
        wanted = r'EM_JS\([^,]*,%s,%s,%s\)' % (re.escape(name), bare(parameters), bare(body))
    else:
        wanted = r'EM_ASM\w*\(%s[,)]' % bare(text)
    return any(re.search(wanted, re.sub(r'/\*.*?\*/|//[^\n]*|\s+', '', source, flags=re.S)) for source in sources)


def pieces_of(given, tree, host=None, beside=(), imports=()):
    """Every piece of JavaScript a module came with, but the compiler's own
    runtime: what its link was given, the scripts kept beside it and the
    imports that run a text."""
    compiler, cache = given['compiler']
    hosts = []
    for path in sorted(glob.glob(os.path.join(host, 'src', '*.c'))) if host else []:
        with open(path, encoding='utf-8') as handle:
            hosts.append(handle.read())

    def text_piece(kind, text, **name):
        words = text.encode()
        return {'kind': kind, **name, 'sha256': hashlib.sha256(words).hexdigest(), 'bytes': len(words),
                'from': 'host' if written_in(hosts, text, **name) else 'core', 'text': text}

    def file_piece(kind, path):
        with open(path, 'rb') as handle:
            words = handle.read()
        for whose, folder in (('host', host), ('core', tree), ('compiler', cache)):
            name = inside(path, folder) if folder else None
            if name:
                return {'kind': kind, 'name': name, 'sha256': hashlib.sha256(words).hexdigest(), 'bytes': len(words), 'from': whose}
        raise SystemExit('the link was given JavaScript from outside the source: %s' % path)

    return ([text_piece('function', text, name=name) for name, text in sorted(given['functions'].items())]
            + [text_piece('inline', text) for text in dict.fromkeys(given['inline'])]
            + [file_piece('library', path) for path in given['libraries'] if not inside(path, os.path.join(compiler, 'src'))]
            + [file_piece('script', path) for path in given['scripts']]
            + [file_piece('file', path) for path in beside]
            + [{'kind': 'import', 'name': name, 'from': 'core'} for name in imports if RUNS_WHAT_IT_IS_HANDED.fullmatch(name)])


def title_of(piece):
    """A piece in a few words."""
    name = piece.get('name') or re.sub(r'\s+', ' ', piece.get('text') or piece.get('for') or '')[:60]
    return '%s %s' % (piece['kind'], name)


def read_already(pieces, named):
    """Holds the pieces a core brought to those its manifest names. Gives each
    piece with what the manifest says it is for, those the manifest does not
    name, and the entries of the manifest the core brought no piece of."""
    def key(piece):
        return piece['kind'], piece.get('name'), piece.get('sha256')
    entries = {}
    for entry in named:
        if entry.get('kind') not in KINDS or not str(entry.get('for') or '').strip():
            raise SystemExit('an entry of javascript: in the manifest needs a kind (%s) and what the piece is for: %s'
                             % (', '.join(KINDS), json.dumps(entry)))
        hashes = entry.get('sha256')
        for one in hashes if isinstance(hashes, list) else [hashes]:
            entries[entry['kind'], entry.get('name'), one] = dict(entry, sha256=one)
    pieces = [dict(piece, **({'for': entries[key(piece)]['for']} if key(piece) in entries else {})) for piece in pieces]
    brought = {key(piece) for piece in pieces if piece['from'] == 'core'}
    return (pieces, [piece for piece in pieces if piece['from'] == 'core' and 'for' not in piece],
            [entry for place, entry in entries.items() if place not in brought])


def words_of(unread, gone):
    """What to say of a build whose JavaScript is not what its manifest names."""
    lines = []
    if unread:
        lines += ['the core brings JavaScript its manifest does not name. Read each piece, and put it in the manifest',
                  'under javascript:, with what it is for:']
    for piece in unread:
        lines += ['', '  - kind: %s' % piece['kind']]
        lines += ['    %s: %s' % (word, piece[word]) for word in ('name', 'sha256') if word in piece]
        lines += ['    for:']
        lines += ['    # %s' % line for line in piece.get('text', '').splitlines()]
    if gone:
        lines += [''] * bool(unread) + ['the manifest names JavaScript the core does not bring:']
        lines += ['  - %s (%s)' % (title_of(entry), str(entry.get('sha256'))[:12]) for entry in gone]
    return '\n'.join(lines)


if __name__ == '__main__':
    sys.exit('this file holds what build_core.py calls to list the JavaScript of a core')
