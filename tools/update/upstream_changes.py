#!/usr/bin/env python3
"""What the original of one core changed since the commit we build, commit by
commit, and what of it reaches our build. The second step of the weekly
update.

usage: upstream_changes.py <core id> [--all] [--files N] [--work <dir>]
       upstream_changes.py <core id> --show <commit>
       upstream_changes.py <core id> --difference
       upstream_changes.py <core id> --looked "<what was decided>"

It lists the commits that can change our module, the oldest first, each with
the files our build reads that it touches (compiled), the makefiles it
touches (how it is built) and the other projects' sources it moves; then it
counts the ones that cannot. --all lists those too.

--show prints one commit's own changes, only in what reaches our build;
--difference prints the difference between the commit we build and the
newest, likewise.

--looked writes in looked_at.json that this core was looked at up to the
newest commit, today, and what was decided. The next report then says how
many commits came after that.
"""
import argparse
import datetime
import os
import sys

import originals

NAMES = {
    originals.COMPILED: 'compiled',
    originals.SUBMODULE: 'carried project',
    originals.BUILT_BY: 'how it is built',
    originals.LICENSED: 'licence',
    originals.NOT_OURS: 'sources we do not build',
    originals.OTHER: 'other files',
}


def written(groups, kinds, limit):
    """A change's files, one line for each kind, at most `limit` names each."""
    lines = []
    for kind in kinds:
        files = groups.get(kind)
        if not files:
            continue
        names = [('%s (new)' if letter == 'A' else '%s (gone)' if letter == 'D' else '%s') % path for path, letter in files]
        more = len(names) - limit
        lines.append('    %s: %s%s' % (NAMES[kind], ', '.join(names[:limit]), ' and %d more' % more if more > 0 else ''))
    return lines


def main():
    parser = argparse.ArgumentParser(description='What an original changed since the commit we build.')
    parser.add_argument('core')
    parser.add_argument('--all', action='store_true')
    parser.add_argument('--files', type=int, default=8)
    parser.add_argument('--show', metavar='COMMIT')
    parser.add_argument('--difference', action='store_true')
    parser.add_argument('--looked', metavar='WORDS')
    parser.add_argument('--work', default=originals.WORK)
    arguments = parser.parse_args()

    manifest = originals.manifest_of(arguments.core)
    origin = manifest['origin']
    try:
        branch, newest = originals.newest_of(origin['repository'])
    except LookupError as error:
        raise SystemExit('%s: %s' % (origin['repository'], error))
    store = originals.history_of(manifest, newest, arguments.work)
    compiled = originals.compiled_by(manifest, arguments.work)

    if arguments.looked:
        originals.write_looked_at(arguments.core, newest, datetime.date.today().isoformat(), arguments.looked)
        print('%s was looked at up to %s: %s' % (arguments.core, newest[:7], arguments.looked))
        return

    if arguments.show or arguments.difference:
        if arguments.show:
            commit = originals.git(store, 'rev-parse', arguments.show + '^{commit}').strip()
            files = originals.raw_changes(originals.git(
                store, 'show', '--raw', '--no-renames', '--no-abbrev', '-m', '--first-parent', '--format=', commit))
            print(originals.git(store, 'show', '-s', '--format=%H%n%an, %cs%n%n%B', commit))
        else:
            files = originals.difference(store, origin['commit'], newest)
        paths = [path for path, _, mode in files if originals.kind_of(path, mode, compiled) in originals.REACHING]
        if not paths:
            print('nothing in it reaches our build')
            return
        ends = [commit + '^', commit] if arguments.show else [origin['commit'], newest]
        sys.stdout.write(originals.git(store, 'diff', *ends, '--', *paths))
        return

    commits = originals.commits_between(store, origin['commit'], newest)
    look = originals.looked_at().get(arguments.core)
    seen = set()
    if look and originals.has_commit(store, look['commit']):
        seen = {commit['commit'] for commit in originals.commits_between(store, origin['commit'], look['commit'])}
    print('%s: %s, %s, %s after the one we build (%s)' % (
        arguments.core, origin['repository'], branch, originals.counted(len(commits), 'commit'), origin['commit'][:7]))
    if compiled is None:
        print('No build of ours here says which files it reads, so every source counts: build it once with tools/build/build_core.py.')
    if look:
        print('Looked at up to %s on %s: %s' % (look['commit'][:7], look['day'], look['words']))
    quiet = 0
    for commit in commits:
        groups = originals.by_kind(commit['files'], compiled)
        reaching = any(kind in groups for kind in originals.REACHING)
        if not reaching and not arguments.all:
            quiet += 1
            continue
        print('\n%s %s%s %s' % (commit['commit'][:9], commit['date'], ' (seen)' if commit['commit'] in seen else '', commit['subject']))
        kinds = list(NAMES) if arguments.all else list(originals.REACHING) + [originals.LICENSED]
        print('\n'.join(written(groups, kinds, arguments.files)) or '    a merge, or no file')
    if quiet:
        print('\n%d more touch nothing our build reads (--all lists them).' % quiet)
    differing = originals.by_kind(originals.difference(store, origin['commit'], newest), compiled)
    print('\nBetween the two ends: %s.' % (', '.join(
        '%d %s' % (len(differing[kind]), NAMES[kind]) for kind in NAMES if differing.get(kind)) or 'no file differs'))


if __name__ == '__main__':
    os.environ.setdefault('GIT_PAGER', 'cat')
    main()
