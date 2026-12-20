#!/usr/bin/env python3
"""How far each core's original has moved since the commit we build.

usage: upstream_report.py [--json <file>] [--markdown <file>]

For each manifest under cores/, it asks GitHub how many commits the
original's default branch holds that the commit we build from does not, the
date of each end, and whether our commit is still on that branch. It reads
and writes nothing on GitHub: it is the part of the recurring update that
only detects (the part that proposes an update needs to write into the
mirrors).

The token is GITHUB_TOKEN, or, on a computer, the one `gh auth token` gives.
Anonymous requests work too, within GitHub's limit of 60 an hour.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
API = 'https://api.github.com'


def token():
    if os.environ.get('GITHUB_TOKEN'):
        return os.environ['GITHUB_TOKEN']
    try:
        return subprocess.run(['gh', 'auth', 'token'], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def get(path, auth):
    request = urllib.request.Request(API + path, headers={
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'retrolab-cores-upstream-report',
        **({'Authorization': 'Bearer ' + auth} if auth else {}),
    })
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def origin_of(manifest_path):
    """The original's repository and the commit we build, from a manifest."""
    text = open(manifest_path, encoding='utf-8').read()
    found = re.search(r'^origin:\s*\n\s+repository:\s*(\S+)\s*\n\s+commit:\s*([0-9a-f]{40})', text, re.M)
    mirror = re.search(r'^mirror:\s*\n(?:\s+.*\n)*?\s+changes:\s*(\d+)', text, re.M)
    if not found:
        return None
    return found.group(1), found.group(2), int(mirror.group(1)) if mirror else 0


def report_core(core, repository, commit, changes, auth):
    entry = {'core': core, 'original': repository, 'base': commit, 'our_changes': changes}
    try:
        info = get('/repos/%s' % repository, auth)
        branch = info['default_branch']
        compare = get('/repos/%s/compare/%s...%s' % (repository, commit, branch), auth)
        base = get('/repos/%s/commits/%s' % (repository, commit), auth)
    except urllib.error.HTTPError as error:
        entry['error'] = 'GitHub answered %d' % error.code
        return entry
    head = compare['commits'][-1] if compare.get('commits') else None
    entry.update({
        'branch': branch,
        'status': compare['status'],  # ahead, identical, diverged or behind
        'ahead_by': compare['ahead_by'],
        'base_date': base['commit']['committer']['date'],
        'head': head['sha'] if head else commit,
        'head_date': head['commit']['committer']['date'] if head else base['commit']['committer']['date'],
        'archived': info.get('archived', False),
    })
    return entry


def markdown(entries):
    lines = [
        '| Core | Original | Commits since ours | Ours, from | Newest, from | Note |',
        '|---|---|---|---|---|---|',
    ]
    for e in entries:
        if 'error' in e:
            lines.append('| %s | %s | | | | %s |' % (e['core'], e['original'], e['error']))
            continue
        note = []
        if e['status'] == 'diverged':
            note.append('our commit is not on %s' % e['branch'])
        if e['archived']:
            note.append('archived')
        if e['our_changes']:
            note.append('%d of ours to carry' % e['our_changes'])
        lines.append('| %s | %s | %d | %s | %s | %s |' % (
            e['core'], e['original'], e['ahead_by'], e['base_date'][:10], e['head_date'][:10], '; '.join(note)))
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--json')
    parser.add_argument('--markdown')
    arguments = parser.parse_args()
    auth = token()
    entries = []
    cores = os.path.join(REPO, 'cores')
    for core in sorted(os.listdir(cores)):
        manifest = os.path.join(cores, core, 'manifest.yaml')
        if not os.path.exists(manifest):
            continue
        origin = origin_of(manifest)
        if not origin:
            entries.append({'core': core, 'original': '?', 'error': 'the manifest names no original commit'})
            continue
        entries.append(report_core(core, *origin, auth))
    entries.sort(key=lambda e: (-(e.get('ahead_by') or 0), e['core']))
    if arguments.json:
        with open(arguments.json, 'w', encoding='utf-8') as handle:
            json.dump(entries, handle, indent=2)
    text = markdown(entries)
    if arguments.markdown:
        with open(arguments.markdown, 'w', encoding='utf-8') as handle:
            handle.write(text)
    sys.stdout.write(text)


if __name__ == '__main__':
    main()
