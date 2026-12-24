#!/usr/bin/env python3
"""Files a build fetches by address, each kept in a cache so that it is fetched once."""
import hashlib
import os
import subprocess
import sys


def name_in(address):
    """The name of the file an address ends in."""
    return address.rsplit('/', 1)[1]


def fetch_file(address, cache):
    """A file from an address, kept in the cache under the name the address ends in."""
    os.makedirs(cache, exist_ok=True)
    target = os.path.join(cache, name_in(address))
    if not os.path.exists(target):
        result = subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location', '--retry', '5',
                                 '--retry-all-errors', '--output', target + '.part', address])
        if result.returncode != 0:
            if os.path.exists(target + '.part'):
                os.remove(target + '.part')
            raise SystemExit('could not fetch %s' % address)
        os.replace(target + '.part', target)
    return target


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


if __name__ == '__main__':
    sys.exit('this file holds what the build scripts call to fetch a file')
