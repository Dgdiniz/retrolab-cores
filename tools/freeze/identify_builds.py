#!/usr/bin/env python3
"""Find, inside each unpacked core package, the source commit it was built from.

A libretro core compiles its version string into the binary, and most cores end
that string with the short commit their Makefile read from git. This reads the
printable strings of each package's WebAssembly binary, keeps the tokens that
look like a short commit, and asks the hosting service whether each one is a
commit of the repository the package itself names. A candidate that the
repository confirms is recorded with its full hash and date; nothing is guessed.

usage: identify_builds.py --unpacked <directory> --out <builds.json> [--no-network]

<directory> holds one folder per package, as the unpacking step leaves them,
each with the package's core.json and its .wasm file. Only bytes are read:
nothing from a package is executed.
"""
import argparse
import json
import os
import re
import subprocess
import sys

TOKEN = re.compile(rb'(?<![0-9A-Za-z])([0-9a-f]{7,10})(?![0-9A-Za-z])')
PRINTABLE = re.compile(rb'[\x20-\x7e]{5,200}')
# Strings every package carries, which are not commits of the core.
NOT_A_CORE_COMMIT = {b'7777777', b'3333333', b'1111111', b'0000000', b'5555555'}


def version_strings(path):
    """Printable strings of the binary that contain a short-commit-shaped token."""
    with open(path, 'rb') as handle:
        data = handle.read()
    found = []
    for match in PRINTABLE.finditer(data):
        text = match.group(0)
        if len(text) > 60:
            continue
        tokens = [t for t in TOKEN.findall(text) if t not in NOT_A_CORE_COMMIT and not t.isdigit()]
        if tokens:
            found.append((text.decode('ascii'), [t.decode('ascii') for t in tokens]))
    return found


def repository_of(core_json):
    repo = (core_json or {}).get('repo') or ''
    match = re.search(r'github\.com[:/]([^/]+)/([^/.]+)', repo)
    return (match.group(1), match.group(2)) if match else None


def confirm(owner, name, short):
    """Ask the hosting service for the commit; returns (full hash, date) or None."""
    result = subprocess.run(
        ['gh', 'api', 'repos/%s/%s/commits/%s' % (owner, name, short),
         '--jq', '[.sha, .commit.committer.date] | @tsv'],
        capture_output=True, text=True)
    if result.returncode != 0:
        return None
    parts = result.stdout.strip().split('\t')
    return (parts[0], parts[1]) if len(parts) == 2 and parts[0].startswith(short) else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--unpacked', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--no-network', action='store_true')
    parser.add_argument('--frontend', default='EmulatorJS/RetroArch',
                        help='repository of the frontend linked into every package')
    args = parser.parse_args()

    builds = []
    for name in sorted(os.listdir(args.unpacked)):
        folder = os.path.join(args.unpacked, name)
        if not os.path.isdir(folder):
            continue
        wasm = [f for f in os.listdir(folder) if f.endswith('.wasm')]
        core_json = None
        if os.path.isfile(os.path.join(folder, 'core.json')):
            with open(os.path.join(folder, 'core.json'), encoding='utf-8') as handle:
                core_json = json.load(handle)
        record = {'id': name, 'repository': None, 'core': None, 'frontend': None, 'candidates': []}
        repo = repository_of(core_json)
        if repo:
            record['repository'] = '%s/%s' % repo
        if not wasm:
            builds.append(record)
            continue
        strings = version_strings(os.path.join(folder, wasm[0]))
        seen = set()
        for text, tokens in strings:
            for token in tokens:
                if token in seen:
                    continue
                seen.add(token)
                record['candidates'].append({'token': token, 'in': text})
        if not args.no_network:
            front_owner, front_name = args.frontend.split('/')
            for candidate in record['candidates']:
                token = candidate['token']
                if repo and record['core'] is None:
                    hit = confirm(repo[0], repo[1], token)
                    if hit:
                        record['core'] = {'commit': hit[0], 'date': hit[1], 'version_string': candidate['in']}
                        continue
                if record['frontend'] is None:
                    hit = confirm(front_owner, front_name, token)
                    if hit:
                        record['frontend'] = {'commit': hit[0], 'date': hit[1]}
        builds.append(record)
        core = record['core']
        print('%-21s %-36s core=%s  frontend=%s  (%d candidates)' % (
            name, record['repository'] or '-',
            (core['commit'][:10] + ' ' + core['date'][:10] + ' "' + core['version_string'] + '"') if core else 'NOT FOUND',
            record['frontend']['commit'][:10] if record['frontend'] else '-',
            len(record['candidates'])))

    with open(args.out, 'w', encoding='utf-8') as handle:
        json.dump(builds, handle, indent=2)
        handle.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
