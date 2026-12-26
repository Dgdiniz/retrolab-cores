#!/usr/bin/env python3
"""An update that was tried, taken: the last step of the weekly update, for
one core. It publishes, so it is run only once whoever answers for the cores
has said yes to the report try_update.py wrote.

usage: accept_update.py <core id>          says what it would do
       accept_update.py <core id> --go     does it
                     [--work <dir>] [--host <libretrolab dir>] [--jobs N]

  1. In our mirror, the commit in use gets a tag, retrolab-<commit>, so the
     source of every build ever served stays there; and the retrolab branch
     moves to the commit that was tried. The branch is pushed only if it is
     still where the manifest says.
  2. The manifest names the new commits: the original's, the mirror's, how
     many of ours, and the other projects' sources the core carries.
  3. tools/build/build_core.py builds it again, now from the mirror, and
     writes the lock. The module has to be, byte for byte, the one that was
     tried.

An update that brings JavaScript the manifest does not name (javascript:) is
refused before anything is published: read the piece, and name it there.

What is left to do, which it says at the end: commit the manifest and the
lock, and put the build in the app.
"""
import argparse
import json
import os
import subprocess
import sys

import originals
import javascript  # originals puts its folder on the path


def push_address(mirror):
    """Where a mirror is written to: GitHub, with this computer's key."""
    if len(mirror['repository'].split('/')) != 2:
        raise SystemExit('the mirror %s is not on GitHub: push it by hand' % mirror['repository'])
    return 'git@github.com:%s.git' % mirror['repository']


def new_manifest(text, manifest, onto, commit, changes, submodules):
    """The manifest's text with the new commits. Only the hashes and the
    count change: the words around them are for a person to go over. A mirror
    with no commit of ours names the original's own commit, so the words that
    name the original and the ones that name the mirror are changed apart."""
    origin, mirror = manifest['origin'], manifest.get('mirror')
    parts = list(text.partition('\nmirror:\n')) if mirror else [text]
    pairs = [(0, origin['commit'], onto)]
    if mirror:
        pairs.append((2, mirror['commit'], commit))
    for submodule in origin.get('submodules') or []:
        if submodules[submodule['path']] != submodule['commit']:
            pairs.append((0, submodule['commit'], submodules[submodule['path']]))
    for _, old, _ in pairs:
        named, known = text.count('commit: ' + old), sum(1 for pair in pairs if pair[1] == old)
        if named != known:
            raise SystemExit('the manifest names the commit %s %d times: change it by hand' % (old[:7], named))
    for part, old, new in pairs:
        if parts[part].count('commit: ' + old) != 1:
            raise SystemExit('the manifest does not name the commit %s where it is expected: change it by hand' % old[:7])
        parts[part] = parts[part].replace('commit: ' + old, 'commit: ' + new)
    text = ''.join(parts)
    if mirror and changes != mirror['changes']:
        line = 'changes: %d' % mirror['changes']
        if text.count(line) != 1:
            raise SystemExit('the manifest counts our commits in more than one place: change it by hand')
        text = text.replace(line, 'changes: %d' % changes)
    return text


def main():
    parser = argparse.ArgumentParser(description='Take an update that was tried.')
    parser.add_argument('core')
    parser.add_argument('--go', action='store_true')
    parser.add_argument('--work', default=originals.WORK)
    parser.add_argument('--host', default=os.path.join(os.path.dirname(originals.REPO), 'libretrolab'))
    parser.add_argument('--jobs', type=int, default=8)
    arguments = parser.parse_args()

    manifest = originals.manifest_of(arguments.core)
    mirror = manifest.get('mirror')
    folder = os.path.join(arguments.work, 'update', arguments.core)
    tree = os.path.join(folder, 'source')
    if not os.path.exists(os.path.join(folder, 'trying.json')) or not os.path.exists(tree):
        raise SystemExit('no update of %s was tried: try_update.py does it' % arguments.core)
    with open(os.path.join(folder, 'trying.json'), encoding='utf-8') as handle:
        onto = json.load(handle)['onto']
    commit = originals.git(tree, 'rev-parse', 'HEAD').strip()
    changes = originals.count_between(tree, onto, commit)
    if onto == manifest['origin']['commit']:
        raise SystemExit('the manifest already names that update')
    trials = [name for name in os.listdir(os.path.join(arguments.work, 'out', arguments.core))
              if name.startswith(commit[:7] + '-try-')]
    if not trials:
        raise SystemExit('the commit %s in %s was never built: run try_update.py' % (commit[:7], tree))
    trial = max((os.path.join(arguments.work, 'out', arguments.core, name) for name in trials), key=os.path.getmtime)
    with open(os.path.join(trial, 'report.json'), encoding='utf-8') as handle:
        tried = json.load(handle)
    submodules = {submodule['path']: submodule['commit'] for submodule in tried['origin']['submodules']}
    _, unread, gone = javascript.read_already(tried.get('javascript') or [], manifest.get('javascript') or [])
    if unread or gone:
        raise SystemExit(javascript.words_of(unread, gone))

    manifest_path = os.path.join(originals.REPO, 'cores', arguments.core, 'manifest.yaml')
    with open(manifest_path, encoding='utf-8') as handle:
        text = new_manifest(handle.read(), manifest, onto, commit, changes, submodules)

    print('%s: the original from %s to %s' % (arguments.core, manifest['origin']['commit'][:7], onto[:7]))
    if mirror:
        tag = 'retrolab-%s' % mirror['commit'][:7]
        print('  the mirror %s: tag %s at %s, and %s from %s to %s (%d commits of ours)' % (
            mirror['repository'], tag, mirror['commit'][:7], mirror['branch'], mirror['commit'][:7], commit[:7], changes))
    print('  the manifest and the lock of cores/%s, with a build that has to be the one tried (%s)' % (arguments.core, tried['build_id']))
    if not arguments.go:
        print('Nothing was done: --go does it.')
        return

    if mirror:
        address = push_address(mirror)
        for words in (['push', '--quiet', address, '%s:refs/tags/%s' % (mirror['commit'], tag)],
                      ['push', '--quiet', '--force-with-lease=refs/heads/%s:%s' % (mirror['branch'], mirror['commit']),
                       address, '%s:refs/heads/%s' % (commit, mirror['branch'])]):
            originals.git(tree, *words)
        print('the mirror is pushed')
    with open(manifest_path, 'w', encoding='utf-8') as handle:
        handle.write(text)
    result = subprocess.run([sys.executable, os.path.join(originals.REPO, 'tools', 'build', 'build_core.py'), arguments.core,
                             '--record', '--jobs', str(arguments.jobs), '--work', arguments.work, '--host', arguments.host],
                            capture_output=True, text=True)
    sys.stdout.write(result.stdout)
    if result.returncode != 0:
        sys.stderr.write(result.stderr[-6000:])
        raise SystemExit('the build from the mirror failed: the manifest is changed and not committed')
    with open(os.path.join(result.stdout.strip().splitlines()[-1], 'report.json'), encoding='utf-8') as handle:
        built = json.load(handle)
    if built['wasm']['sha256'] != tried['wasm']['sha256'] or built['module']['sha256'] != tried['module']['sha256']:
        raise SystemExit('the build is not the one that was tried (%s against %s): find out why before anything is committed'
                         % (built['build_id'], tried['build_id']))
    print('It is, byte for byte, the build that was tried.')
    print('Now: go over the words of cores/%s/manifest.yaml, commit it with its lock, and put %s in the app.'
          % (arguments.core, built['build_id']))


if __name__ == '__main__':
    main()
