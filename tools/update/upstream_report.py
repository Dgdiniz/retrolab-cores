#!/usr/bin/env python3
"""How far each core's original has moved since the commit we build, and how
much of that reaches a build of ours. The first step of the weekly update.

usage: upstream_report.py [--json <file>] [--work <dir>] [--host <libretrolab dir>]
                          [--core <id>]...

For each manifest under cores/, it asks the original's host for the newest
commit of the default branch. For a core that moved, it brings that history
to this computer (originals.py says where) and counts:

  - the commits since the one we build, and since the last look
    (looked_at.json, written by upstream_changes.py --looked);
  - how many of them can change our module: they touch a file our build reads,
    a makefile, or another project's source the core carries;
  - how many files our build reads differ between the two ends.

Which files a build reads is a list the build itself writes (compiled.json,
by tools/build/build_core.py). A core with no such build in the work folder
is counted by every source file, and its row says so: building it once
makes its row exact.

The last line compares the libretro.h the host carries with the newest
one of RetroArch's repository, where it comes from.

It writes nothing on any host and changes nothing in this repository. The
table is also kept in <work>/update/reports/, one file a day.
"""
import argparse
import concurrent.futures
import datetime
import json
import os
import subprocess
import sys

import originals

HEADER = {'origin': {'repository': 'libretro/RetroArch', 'commit': None}, 'path': 'libretro-common/include/libretro.h'}


def report_core(manifest, newest, seen, work):
    """What one core's row says."""
    origin = manifest['origin']
    entry = {'core': manifest['id'], 'original': origin['repository'], 'base': origin['commit'],
             'our_changes': (manifest.get('mirror') or {}).get('changes', 0)}
    if isinstance(newest, Exception):
        entry['error'] = str(newest)
        return entry
    entry['branch'], entry['newest'] = newest
    if newest[1] == origin['commit']:
        entry['ahead_by'] = 0
        return entry
    store = originals.history_of(manifest, newest[1], work)
    base = origin['commit']
    compiled = originals.compiled_by(manifest, work)
    commits = originals.commits_between(store, base, newest[1])
    files = originals.difference(store, base, newest[1])
    kinds = originals.by_kind(files, compiled)
    entry.update({
        'ahead_by': len(commits),
        'on_branch': originals.is_ancestor(store, base, newest[1]),
        'knows_files': compiled is not None,
        'reaching': [commit['commit'] for commit in commits if originals.reaches(commit['files'], compiled)],
        'files_that_differ': len(kinds.get(originals.COMPILED, [])),
        'licence_files': sorted(path for path, _ in kinds.get(originals.LICENSED, [])),
        'base_date': originals.git(store, 'show', '-s', '--format=%cs', base).strip(),
        'newest_date': originals.git(store, 'show', '-s', '--format=%cs', newest[1]).strip(),
    })
    look = seen.get(manifest['id'])
    if look and originals.has_commit(store, look['commit']) and originals.is_ancestor(store, look['commit'], newest[1]):
        entry['looked'] = look
        entry['since_look'] = originals.count_between(store, look['commit'], newest[1])
    return entry


def row(entry):
    if 'error' in entry:
        return '| %s | %s | | | | | | | %s |' % (entry['core'], entry['original'], entry['error'])
    if entry['ahead_by'] == 0:
        return None
    note = []
    if not entry['on_branch']:
        note.append('our commit is not on %s' % entry['branch'])
    if not entry['knows_files']:
        note.append('counted by every source: build it here once')
    if entry['licence_files']:
        note.append('a licence file changed')
    if entry['our_changes']:
        note.append('%d of ours to carry' % entry['our_changes'])
    if 'looked' in entry:
        note.append('looked at on %s: %s' % (entry['looked']['day'], entry['looked']['words']))
    return '| %s | %s | %d | %s | %d | %d | %s | %s | %s |' % (
        entry['core'], entry['original'], entry['ahead_by'],
        entry.get('since_look', entry['ahead_by']), len(entry['reaching']), entry['files_that_differ'],
        entry['base_date'], entry['newest_date'], '; '.join(note))


def markdown(entries, header_line):
    moved = [line for line in (row(entry) for entry in entries) if line]
    still = [entry['core'] for entry in entries if entry.get('ahead_by') == 0]
    lines = []
    if moved:
        lines += ['| Core | Original | Commits since ours | Since the last look | Can change our module | '
                  'Files of ours that differ | Ours, from | Newest, from | Note |',
                  '|---|---|---|---|---|---|---|---|---|'] + moved + ['']
    lines.append('%d of %d cores are at their original\'s newest commit%s' % (
        len(still), len(entries), ': %s.' % ', '.join(still) if still else '.'))
    if header_line:
        lines.append(header_line)
    return '\n'.join(lines) + '\n'


def header_line_of(host, work):
    """Whether the libretro.h the host is built with is still the newest."""
    ours = os.path.join(host, 'host', 'include', 'libretro.h')
    if not os.path.exists(ours):
        return None
    try:
        branch, newest = originals.newest_of(HEADER['origin']['repository'])
    except LookupError as error:
        return 'libretro.h was not compared: %s' % error
    folder = os.path.join(work, 'update', 'git', 'libretro.h')
    if not os.path.exists(folder):
        os.makedirs(folder)
        originals.git(folder, 'init', '--quiet', '--bare')
        originals.git(folder, 'remote', 'add', 'origin', originals.git_url_of(HEADER['origin']['repository']))
        originals.git(folder, 'config', 'remote.origin.promisor', 'true')
        originals.git(folder, 'config', 'remote.origin.partialclonefilter', 'blob:none')
    originals.git(folder, 'fetch', '--quiet', '--no-tags', '--depth=1', '--filter=blob:none', 'origin', newest)
    text = originals.git(folder, 'show', '%s:%s' % (newest, HEADER['path']))
    kept = os.path.join(work, 'update', 'libretro.h')
    with open(kept, 'w', encoding='utf-8') as handle:
        handle.write(text)
    apart = subprocess.run(['git', 'diff', '--no-index', '--numstat', ours, kept], capture_output=True, text=True).stdout.split()
    if not apart:
        return 'The host\'s libretro.h is the newest one (RetroArch, %s, %s).' % (branch, newest[:7])
    return ('The host\'s libretro.h is not the newest one: RetroArch\'s (%s, %s) has %s lines the host\'s lacks, '
            'and lacks %s it has. The newest is in %s.' % (branch, newest[:7], apart[0], apart[1], kept))


def main():
    parser = argparse.ArgumentParser(description='How far each original has moved since the commit we build.')
    parser.add_argument('--json')
    parser.add_argument('--work', default=originals.WORK)
    parser.add_argument('--host', default=os.path.join(os.path.dirname(originals.REPO), 'libretrolab'))
    parser.add_argument('--core', action='append')
    arguments = parser.parse_args()

    manifests = [manifest for manifest in originals.manifests() if not arguments.core or manifest['id'] in arguments.core]
    seen = originals.looked_at()
    repositories = sorted({manifest['origin']['repository'] for manifest in manifests})

    def ask(repository):
        try:
            return originals.newest_of(repository)
        except (LookupError, subprocess.TimeoutExpired) as error:
            return LookupError(str(error))

    # Two cores of one original share its repository here, so they are read
    # one after the other; different originals side by side.
    def read(repository):
        return [report_core(manifest, newest[repository], seen, arguments.work)
                for manifest in manifests if manifest['origin']['repository'] == repository]

    with concurrent.futures.ThreadPoolExecutor(12) as pool:
        newest = dict(zip(repositories, pool.map(ask, repositories)))
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        entries = [entry for group in pool.map(read, repositories) for entry in group]
    entries.sort(key=lambda entry: (-len(entry.get('reaching') or []), -(entry.get('ahead_by') or 0), entry['core']))

    text = markdown(entries, None if arguments.core else header_line_of(arguments.host, arguments.work))
    if not arguments.core:
        reports = os.path.join(arguments.work, 'update', 'reports')
        os.makedirs(reports, exist_ok=True)
        with open(os.path.join(reports, '%s.md' % datetime.date.today().isoformat()), 'w', encoding='utf-8') as handle:
            handle.write(text)
    if arguments.json:
        with open(arguments.json, 'w', encoding='utf-8') as handle:
            json.dump(entries, handle, indent=2)
            handle.write('\n')
    sys.stdout.write(text)


if __name__ == '__main__':
    main()
