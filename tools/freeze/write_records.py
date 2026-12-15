#!/usr/bin/env python3
"""Write the record that goes beside a set of copied packages.

Joins what the three earlier steps left (what was fetched, the commit each
package was built from, the source archives) into one file a reader can open
beside the packages: for each package its size and SHA-256, where it was
copied from, the repository and commit of its core, the commit of the
frontend linked into it, the compiler the binary names, and the archive that
holds its source.

usage: write_records.py --set <directory> --channel NAME [--channel NAME ...] --out <packages.json> [--own]

<directory> holds manifest.json, builds.json, unpacked/ and sources/sources.json.

With --own the packages are ones we built ourselves and already serve: the
record says what each binary tells about its origin, names no source archive
(none was kept when they were built), and says so.
"""
import argparse
import json
import os
import re
import sys

COMPILER = re.compile(rb'(\d+\.\d+\.\d+(?:git)?) \(https?:/+github\.com/llvm/llvm-project ([0-9a-f]{40})\)')


def compiler_of(folder):
    if not os.path.isdir(folder):
        return None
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
    parser.add_argument('--own', action='store_true')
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
        }
        if args.own:
            entry['served_at'] = record['url']
            entry['read_at'] = record['fetched_at']
        else:
            entry['copied_from'] = record['url']
            entry['copied_at'] = record['fetched_at']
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
        archives = archive_of.get(identifier)
        core = build.get('core')
        if core and build.get('repository'):
            entry['core'] = {
                'repository': 'https://github.com/' + build['repository'],
                'commit': core['commit'],
                'commit_date': core['date'],
                'version_string': core['version_string'].strip(),
            }
            if archives:
                entry['core']['source'] = 'sources/' + archives['core']
        frontend = build.get('frontend')
        if frontend:
            entry['frontend'] = {
                'repository': 'https://github.com/' + args.frontend,
                'commit': frontend['commit'],
                'commit_date': frontend['date'],
            }
            if archives:
                entry['frontend']['source'] = 'sources/' + archives['frontend']
        entry['compiler'] = compiler_of(folder)
        if args.own:
            entry['origin'] = 'identified by the binary' if 'core' in entry else 'not identified by the binary'
        packages.append(entry)

    if args.own:
        about = (
            'Core packages built by us and served from this bucket. No record was kept when each was '
            'built, so this one is read back from the files: the commit a binary names for its core '
            'and for the frontend linked into it, where it names one, and the compiler. A commit '
            'listed here was confirmed to exist in the repository beside it; our own changes on top '
            'of it, where there were any, are not in this record, and no source archive is kept '
            'beside these packages.'
        )
    else:
        about = (
            'Core packages copied byte for byte from the server named in each entry, kept here so '
            'they cannot change. Each binary carries the commit its core was built from; that commit '
            'was confirmed in the repository the package itself names, and the source of exactly '
            'that commit is in the archive named beside it, with the source of the frontend linked '
            'into the package. sources.json lists the archives and the commits their submodules are '
            'pinned at.'
        )
    document = {'about': about, 'packages': packages}
    with open(args.out, 'w', encoding='utf-8') as handle:
        json.dump(document, handle, indent=2)
        handle.write('\n')
    missing = [p['id'] for p in packages if 'core' not in p or 'frontend' not in p]
    print('%d packages -> %s%s' % (len(packages), args.out, ('; without a confirmed commit: ' + ', '.join(missing)) if missing else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
