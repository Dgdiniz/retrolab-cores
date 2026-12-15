#!/usr/bin/env python3
"""Download the source each identified package was built from.

Reads the build records written by identify_builds.py and, for every package
whose commit was confirmed, downloads the source archive of exactly that commit
from the hosting service, and the archive of the frontend commit linked into
it. An archive made by the hosting service leaves submodules out, so the
commit each submodule is pinned at is recorded beside it: the complete source
can be rebuilt from the record.

usage: fetch_sources.py --builds <builds.json> --out <directory> [--only ID ...]

Writes <directory>/<repository>-<commit12>.tar.gz per distinct commit and
<directory>/sources.json. Archives are opaque bytes here: nothing is unpacked.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request


def download(url, target):
    request = urllib.request.Request(url, headers={'User-Agent': 'core-source-fetch'})
    digest = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(request, timeout=600) as response, open(target + '.part', 'wb') as handle:
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            handle.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    os.replace(target + '.part', target)
    return size, digest.hexdigest()


def gh(path, jq):
    result = subprocess.run(['gh', 'api', path, '--jq', jq], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def submodules(repository, commit):
    """The submodules a commit declares, each with the commit it is pinned at."""
    text = gh('repos/%s/contents/.gitmodules?ref=%s' % (repository, commit), '.content')
    if not text:
        return []
    listing = base64.b64decode(text).decode('utf-8', 'replace')
    pins = []
    current = {}
    for line in listing.splitlines():
        line = line.strip()
        if line.startswith('[submodule'):
            if current:
                pins.append(current)
            current = {}
        match = re.match(r'(path|url)\s*=\s*(.+)', line)
        if match:
            current[match.group(1)] = match.group(2).strip()
    if current:
        pins.append(current)
    for pin in pins:
        if 'path' in pin:
            pin['commit'] = gh('repos/%s/contents/%s?ref=%s' % (repository, pin['path'], commit), '.sha')
    return pins


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--builds', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--only', action='append')
    parser.add_argument('--frontend', default='EmulatorJS/RetroArch')
    args = parser.parse_args()

    with open(args.builds, encoding='utf-8') as handle:
        builds = json.load(handle)
    os.makedirs(args.out, exist_ok=True)

    archives = {}

    def archive_of(repository, commit):
        key = (repository, commit)
        if key in archives:
            return archives[key]
        name = '%s-%s.tar.gz' % (repository.split('/')[1], commit[:12])
        target = os.path.join(args.out, name)
        url = 'https://codeload.github.com/%s/tar.gz/%s' % (repository, commit)
        if os.path.isfile(target):
            with open(target, 'rb') as handle:
                data = handle.read()
            size, digest = len(data), hashlib.sha256(data).hexdigest()
        else:
            size, digest = download(url, target)
        record = {'repository': repository, 'commit': commit, 'file': name, 'url': url,
                  'bytes': size, 'sha256': digest, 'submodules': submodules(repository, commit)}
        archives[key] = record
        print('ok  %-52s %10d  %d submodules' % (name, size, len(record['submodules'])))
        return record

    packages = []
    for build in builds:
        if args.only and build['id'] not in args.only:
            continue
        entry = {'id': build['id'], 'core': None, 'frontend': None}
        if build.get('core') and build.get('repository'):
            entry['core'] = archive_of(build['repository'], build['core']['commit'])['file']
        if build.get('frontend'):
            entry['frontend'] = archive_of(args.frontend, build['frontend']['commit'])['file']
        packages.append(entry)

    with open(os.path.join(args.out, 'sources.json'), 'w', encoding='utf-8') as handle:
        json.dump({'packages': packages, 'archives': list(archives.values())}, handle, indent=2)
        handle.write('\n')
    total = sum(a['bytes'] for a in archives.values())
    print('%d archives, %.1f MB -> %s' % (len(archives), total / 1e6, os.path.join(args.out, 'sources.json')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
