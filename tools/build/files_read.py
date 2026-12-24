#!/usr/bin/env python3
"""Runs the compiler as it was asked to be run and then, apart, asks it which
files that compile reads. It keeps both: the command and the answer.

emcc starts its compiler through the command EM_COMPILER_WRAPPER names, when
there is one. build_core.py names this file while it compiles a core, and in
RL_FILES_READ the folder the lists go to.

The compile is run word for word as it was asked for, and its answer is this
command's. Nothing may be added to it: a makefile that tries the compiler's
options one by one, to see which it takes, reads that answer, and an option
of ours that fails on what it tries them with (/dev/null) has it leave out
one it wanted. PicoDrive's leaves out the optimization across files that way,
and the core that comes out is a quarter slower with every check passing.

The list comes from a second run, which only reads. What becomes of that run
never counts: a compile it fails on is kept with no list.

SPDX-License-Identifier: MIT
"""
import json
import os
import subprocess
import sys
import tempfile

# The options that ask for such a list too, or say where it goes: the second
# run has its own. Those of the second row are followed by a word.
LISTING = ('-M', '-MM', '-MD', '-MMD', '-MP', '-MG', '-MV')
LISTING_WITH_A_WORD = ('-MF', '-MT', '-MQ', '-MJ')


# What has the compiler write a precompiled header, past its driver: in the
# second run it would write that header again, over the one the compile left,
# and with the list in its place.
WRITES_A_HEADER = ('-Xclang', '-emit-pch')


def names_the_output(word):
    """Whether a word is where the compile writes, joined to its option: emcc
    says it so for a precompiled header. -objc... and -object... are options
    of their own."""
    return word.startswith('-o') and word != '-o' and not word.startswith('-obj')


def question(command):
    """The command that lists what a compile reads, on its standard output;
    None when the command compiles nothing to a file."""
    if '-c' not in command[1:] and '-S' not in command[1:]:
        return None
    asked = [command[0]]
    words = iter(command[1:])
    for word in words:
        if word == WRITES_A_HEADER[1] and asked[-1] == WRITES_A_HEADER[0]:
            asked.pop()
        elif word == '-o' or word in LISTING_WITH_A_WORD:
            next(words, None)
        elif (word not in ('-c', '-S') and word not in LISTING and not word.startswith(LISTING_WITH_A_WORD)
              and not names_the_output(word)):
            asked.append(word)
    return asked + ['-M']


def main():
    command = sys.argv[1:]
    status = subprocess.run(command).returncode
    folder = os.environ.get('RL_FILES_READ')
    asked = question(command) if status == 0 and folder else None
    if asked:
        answer = subprocess.run(asked, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        # The names in the answer are relative to the folder the compile ran in.
        kept = {'folder': os.getcwd(), 'command': command, 'answered': answer.returncode == 0}
        handle, _ = tempfile.mkstemp(suffix='.txt', dir=folder)
        with os.fdopen(handle, 'wb') as file:
            file.write(json.dumps(kept).encode() + b'\n' + (answer.stdout if kept['answered'] else b''))
    # A compiler a signal ended has a negative status here; the shell's way of saying it is 128 and the signal.
    return status if status >= 0 else 128 - status


if __name__ == '__main__':
    sys.exit(main())
