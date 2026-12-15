#!/usr/bin/env python3
"""Download core packages and record exactly what was received.

Reads a list of packages (id, channel, file), fetches each one from the server
its channel names, and writes the bytes next to a manifest holding, per file,
its size, its SHA-256 and the response headers that identify the object. The
manifest is what a later step compares against before any copy is published.

usage: fetch_packages.py --list <packages.json> --out <directory> [--channel NAME ...]

The list is an array of objects with "id", "channel" and "dataFile". Nothing is
executed or unpacked here: the files are opaque bytes.
"""
import argparse
import datetime
import hashlib
import json
import os
import sys
import urllib.request

BASES = {
    'stable': 'https://cdn.emulatorjs.org/stable/data/cores',
    'nightly': 'https://cdn.emulatorjs.org/nightly/data/cores',
    'retrolab': 'https://cores.retrolab.games',
}
KEPT_HEADERS = ('etag', 'last-modified', 'content-type', 'content-length', 'cache-control', 'age')


def fetch(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'core-package-fetch'})
    with urllib.request.urlopen(request, timeout=120) as response:
        body = response.read()
        headers = {k.lower(): v for k, v in response.getheaders()}
        return response.status, headers, body


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--list', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--channel', action='append', help='only these channels (default: all)')
    args = parser.parse_args()

    with open(args.list, encoding='utf-8') as handle:
        rows = json.load(handle)
    os.makedirs(args.out, exist_ok=True)

    records = []
    failed = 0
    for row in rows:
        channel = row['channel']
        if args.channel and channel not in args.channel:
            continue
        name = row['dataFile']
        url = BASES[channel] + '/' + name
        target = os.path.join(args.out, channel, name)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        try:
            status, headers, body = fetch(url)
        except Exception as error:  # a failed download is reported, never skipped silently
            print('FAILED %-22s %s: %s' % (row['id'], url, error))
            failed += 1
            continue
        with open(target, 'wb') as handle:
            handle.write(body)
        digest = hashlib.sha256(body).hexdigest()
        record = {
            'id': row['id'],
            'channel': channel,
            'file': name,
            'url': url,
            'status': status,
            'bytes': len(body),
            'sha256': digest,
            'headers': {k: headers[k] for k in KEPT_HEADERS if k in headers},
            'fetched_at': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        }
        records.append(record)
        print('ok     %-22s %-8s %9d  %s' % (row['id'], channel, len(body), digest[:16]))

    with open(os.path.join(args.out, 'manifest.json'), 'w', encoding='utf-8') as handle:
        json.dump(records, handle, indent=2)
        handle.write('\n')
    print('%d fetched, %d failed -> %s' % (len(records), failed, os.path.join(args.out, 'manifest.json')))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
