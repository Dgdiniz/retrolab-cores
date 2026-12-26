#!/usr/bin/env python3
"""What one build asked of the machine it ran on, as a Markdown table.

usage: measure_ci_build.py <core id> <work root>

Reads, under <work root>: the report of the build (work/out/<id>/*/report.json),
what /usr/bin/time wrote (time.txt) and the free disk before the build
(free-before); measures the work folder and the free disk now. Prints a table
for the run's summary. A build that failed has no report: the table then says
so, with what the machine measured.
"""

import glob
import json
import os
import shutil
import subprocess
import sys

from javascript import title_of


def folder_bytes(path):
    if not os.path.isdir(path):
        return None
    return int(subprocess.run(['du', '-sb', path], capture_output=True, text=True).stdout.split()[0])


def mib(value):
    return '—' if value is None else '%.0f MiB' % (value / 1048576)


def time_fields(path):
    fields = {}
    if os.path.exists(path):
        with open(path, encoding='utf-8') as handle:
            for line in handle:
                key, _, value = line.strip().rpartition(': ')
                fields[key] = value
    return fields


def main():
    core, root = sys.argv[1], sys.argv[2]
    reports = glob.glob(os.path.join(root, 'work', 'out', core, '*', 'report.json'))
    report = None
    if reports:
        with open(reports[0], encoding='utf-8') as handle:
            report = json.load(handle)
    timed = time_fields(os.path.join(root, 'time.txt'))
    free_before = None
    if os.path.exists(os.path.join(root, 'free-before')):
        with open(os.path.join(root, 'free-before'), encoding='utf-8') as handle:
            free_before = int(handle.read().strip())
    free_now = shutil.disk_usage(root).free
    rows = [
        ('build', report['build_id'] if report else 'no report: the build failed'),
        ('wasm', '%d bytes, SHA-256 %s' % (report['wasm']['bytes'], report['wasm']['sha256']) if report else '—'),
        ('script', 'SHA-256 %s' % report['module']['sha256'] if report else '—'),
        ('JavaScript of its own', ', '.join(title_of(piece).replace('|', '\\|') for piece in report['javascript']
                                            if piece['from'] == 'core') or 'none' if report else '—'),
        ('checks', ', '.join('%s %s' % (check['name'], {True: 'passed', False: 'FAILED', None: 'not run'}[check['passed']])
                             for check in report['checks']) if report else '—'),
        ('compile', '%s s' % report['cost']['compile_seconds'] if report else '—'),
        ('whole build', timed.get('Elapsed (wall clock) time (h:mm:ss or m:ss)', '—')),
        ('most memory', '%.0f MiB' % (int(timed['Maximum resident set size (kbytes)']) / 1024)
         if 'Maximum resident set size (kbytes)' in timed else '—'),
        ('work folder', mib(folder_bytes(os.path.join(root, 'work')))),
        ('Emscripten tools', mib(folder_bytes('emsdk'))),
        ('free disk', '%s before, %s after' % (mib(free_before), mib(free_now))),
        ('processors', str(os.cpu_count())),
    ]
    print('### %s\n' % core)
    print('| | |\n|---|---|')
    for name, value in rows:
        print('| %s | %s |' % (name, value))
    print()


if __name__ == '__main__':
    main()
