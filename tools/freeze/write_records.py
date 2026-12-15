#!/usr/bin/env python3
"""Write the record that goes beside a set of copied packages.

Joins what the three earlier steps left (what was fetched, the commit each
package was built from, the source archives) into one file a reader can open
beside the packages: for each package its size and SHA-256, where it was
copied from, the repository and commit of its core, the commit of the
frontend linked into it, the compiler the binary names, and the archive that
holds its source.

usage: write_records.py --set <directory> --channel NAME [--channel NAME ...] --out <packages.json>

<directory> holds manifest.json, builds.json, unpacked/ and sources/sources.json.
"""
import argparse
import json
import os
import re
import sys

COMPILER = re.compile(rb'(\d+\.\d+\.\d+(?:git)?) \(https?:/+github\.com/llvm/llvm-project ([0-9a-f]{40})\)')


def compiler_of(folder):
    for name in os.listdir(folder):
        if name.endswith('.wasm'):
            with open(os.path.join(folder, name), 'rb') as handle:
                match = COMPILER.search(handle.read())
            if match:
                return {'clang': match.group(1).decode(), 'llvm_commit': match.group(2).decode()}
    return None


def load(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--set', required=True)
    parser.add_argument('--channel', action='append', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--frontend', default='EmulatorJS/RetroArch')
    args = parser.parse_args()

    fetched = {r['id']: r for r in load(os.path.join(args.set, 'manifest.json'))}
    builds = {b['id']: b for b in load(os.path.join(args.set, 'builds.json'))}
    sources = load(os.path.join(args.set, 'sources', 'sources.json'))
    archive_of = {p['id']: p for p in sources['packages']}

    packages = []
    for identifier, record in sorted(fetched.items()):
        if record['channel'] not in args.channel:
            continue
        folder = os.path.join(args.set, 'unpacked', identifier)
        build = builds.get(identifier, {})
        entry = {
            'id': identifier,
            'file': record['file'],
            'bytes': record['bytes'],
            'sha256': record['sha256'],
            'copied_from': record['url'],
            'copied_at': record['fetched_at'],
        }
        for meta, key in (('build.json', 'declares'), ('core.json', None)):
            path = os.path.join(folder, meta)
            if not os.path.isfile(path):
                continue
            data = load(path)
            if key:
                entry[key] = data
            else:
                entry['make'] = data.get('makeoptions')
                entry['license_file'] = data.get('license') or None
        core = build.get('core')
        if core and build.get('repository'):
            entry['core'] = {
                'repository': 'https://github.com/' + build['repository'],
                'commit': core['commit'],
                'commit_date': core['date'],
                'version_string': core['version_string'].strip(),
                'source': 'sources/' + archive_of[identifier]['core'],
            }
        frontend = build.get('frontend')
        if frontend:
            entry['frontend'] = {
                'repository': 'https://github.com/' + args.frontend,
                'commit': frontend['commit'],
                'commit_date': frontend['date'],
                'source': 'sources/' + archive_of[identifier]['frontend'],
            }
        entry['compiler'] = compiler_of(folder)
        packages.append(entry)

    document = {
        'about': (
            'Core packages copied byte for byte from the server named in each entry, kept here so '
            'they cannot change. Each binary carries the commit its core was built from; that commit '
            'was confirmed in the repository the package itself names, and the source of exactly '
            'that commit is in the archive named beside it, with the source of the frontend linked '
            'into the package. sources.json lists the archives and the commits their submodules are '
            'pinned at.'
        ),
        'packages': packages,
    }
    with open(args.out, 'w', encoding='utf-8') as handle:
        json.dump(document, handle, indent=2)
        handle.write('\n')
    missing = [p['id'] for p in packages if 'core' not in p or 'frontend' not in p]
    print('%d packages -> %s%s' % (len(packages), args.out, ('; without a confirmed commit: ' + ', '.join(missing)) if missing else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
