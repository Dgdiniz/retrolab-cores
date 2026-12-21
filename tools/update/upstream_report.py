#!/usr/bin/env python3
"""How far each core's original has moved since the commit we build.

usage: upstream_report.py [--json <file>] [--markdown <file>]

For each manifest under cores/, it asks the service the original is on how
many commits the original's default branch holds that the commit we build
from does not, the date of each end, and whether our commit is still on that
branch. It only reads, and writes nothing on any host: it is the part of the
recurring update that only detects (the part that proposes an update needs
to write into the mirrors).

An original is on GitHub when its manifest names it owner/name, and on
another host when the name starts with the host, as in
codeberg.org/owner/name (the rule build_core.py follows). Codeberg runs
Forgejo, whose comparison of two commits answers only in a repository whose
pull requests are open: there the figures come from its list of commits,
which counts the commits on one side and not on the other.

The token is GITHUB_TOKEN, or, on a computer, the one `gh auth token` gives.
Anonymous requests work too, within GitHub's limit of 60 an hour. Other hosts
are asked without a token.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
API = 'https://api.github.com'
# The hosts besides GitHub an original may be on, each with the address of
# its Forgejo's API.
FORGEJO = {'codeberg.org': 'https://codeberg.org/api/v1'}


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


def ask_forgejo(api, path):
    """What a Forgejo answers, and the number of items a list of its holds in
    all, which it gives in a header."""
    request = urllib.request.Request(api + path, headers={
        'Accept': 'application/json',
        'User-Agent': 'retrolab-cores-upstream-report',
    })
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response), response.headers.get('X-Total-Count')


def in_utc(stamp):
    """A date as Forgejo writes it, in the committer's time zone, written in
    UTC as GitHub writes it."""
    moment = datetime.datetime.fromisoformat(stamp).astimezone(datetime.timezone.utc)
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


def report_forgejo(entry, host, name, commit):
    """The figures of report_core, from a Forgejo: the commits on the branch
    and not on ours, the newest of them, and the commits on ours and not on
    the branch."""
    api = FORGEJO[host]
    lean = 'stat=false&verification=false&files=false'

    def listed(tip, leaving_out):
        items, total = ask_forgejo(api, '/repos/%s/commits?sha=%s&not=%s&limit=1&%s' % (
            name, urllib.parse.quote(tip, safe=''), urllib.parse.quote(leaving_out, safe=''), lean))
        return items, int(total)
    try:
        info, _ = ask_forgejo(api, '/repos/%s' % name)
        branch = info['default_branch']
        newer, ahead = listed(branch, commit)
        _, behind = listed(commit, branch)
        base, _ = ask_forgejo(api, '/repos/%s/git/commits/%s?%s' % (name, commit, lean))
    except urllib.error.HTTPError as error:
        entry['error'] = '%s answered %d' % (host, error.code)
        return entry
    status = {(False, False): 'identical', (True, False): 'ahead', (False, True): 'behind', (True, True): 'diverged'}
    base_date = in_utc(base['commit']['committer']['date'])
    entry.update({
        'branch': branch,
        'status': status[(ahead > 0, behind > 0)],
        'ahead_by': ahead,
        'base_date': base_date,
        'head': newer[0]['sha'] if ahead else commit,
        'head_date': in_utc(newer[0]['commit']['committer']['date']) if ahead else base_date,
        'archived': info.get('archived', False),
    })
    return entry


def report_core(core, repository, commit, changes, auth):
    entry = {'core': core, 'original': repository, 'base': commit, 'our_changes': changes}
    parts = repository.split('/')
    if len(parts) == 3:
        if parts[0] not in FORGEJO:
            entry['error'] = 'the report knows no host %s' % parts[0]
            return entry
        return report_forgejo(entry, parts[0], '%s/%s' % (parts[1], parts[2]), commit)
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
