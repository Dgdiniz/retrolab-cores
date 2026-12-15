#!/usr/bin/env python3
"""Check that a published set is byte for byte the set on disk.

Downloads every object of the set from its public address and compares its
size and SHA-256 with the local file, and reports the caching and cross-origin
headers a browser will see.

usage: verify_set.py --set <directory> --base <public url of the prefix> --channel NAME [...] [--origin URL ...]
"""
import argparse
import hashlib
import os
import sys
import urllib.request


def fetch(url, origin=None):
    headers = {'User-Agent': 'core-package-verify'}
    if origin:
        headers['Origin'] = origin
    request = urllib.request.Request(url, headers=headers)
    digest = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(request, timeout=600) as response:
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
        return response.status, {k.lower(): v for k, v in response.getheaders()}, size, digest.hexdigest()


def local(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return os.path.getsize(path), digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--set', required=True)
    parser.add_argument('--base', required=True)
    parser.add_argument('--channel', action='append', required=True)
    parser.add_argument('--origin', action='append', default=[])
    args = parser.parse_args()

    objects = []
    for channel in args.channel:
        folder = os.path.join(args.set, channel)
        for name in sorted(os.listdir(folder)):
            if os.path.isfile(os.path.join(folder, name)):
                objects.append((name, os.path.join(folder, name)))
    sources = os.path.join(args.set, 'sources')
    for name in sorted(os.listdir(sources)):
        if name.endswith('.tar.gz'):
            objects.append(('sources/' + name, os.path.join(sources, name)))
    objects.append(('packages.json', os.path.join(args.set, 'packages.json')))
    objects.append(('sources.json', os.path.join(sources, 'sources.json')))

    bad = 0
    caching = {}
    for key, path in objects:
        size, digest = local(path)
        try:
            status, headers, got_size, got_digest = fetch(args.base.rstrip('/') + '/' + key, args.origin[0] if args.origin else None)
        except Exception as error:
            print('FAIL %-60s %s' % (key, error))
            bad += 1
            continue
        same = status == 200 and got_size == size and got_digest == digest
        if not same:
            bad += 1
        caching.setdefault(headers.get('cache-control', '(none)'), 0)
        caching[headers.get('cache-control', '(none)')] += 1
        print('%s %-60s %10d %s' % ('ok  ' if same else 'FAIL', key, got_size, got_digest[:16]))
    print('%d objects, %d differ' % (len(objects), bad))
    for value, count in caching.items():
        print('cache-control %r on %d' % (value, count))
    for origin in args.origin:
        _, headers, _, _ = fetch(args.base.rstrip('/') + '/packages.json', origin)
        print('origin %s -> access-control-allow-origin: %s' % (origin, headers.get('access-control-allow-origin')))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
