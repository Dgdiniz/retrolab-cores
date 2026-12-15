#!/usr/bin/env python3
"""Try the build recipe on a core's source archive and say how far it gets.

A first look at a core before it has a manifest: unpack the archive, compile
the core as a library with its own makefile (gathering the objects where the
makefile would link), link it with the host, and run the host's headless
checks and the determinism test with a game. Nothing is fixed and nothing
is kept but the report; a core that passes a step here still needs its
manifest, its lock and a look at its licence.

usage: try_recipe.py <id> <source archive> <game file>
                     [--directory <dir>] [--makefile <file>] [--argument <arg>]...
                     [--system <file>]... [--late-port N] [--frames N] [--seeds 1,2]
                     [--work <dir>] [--host <libretrolab dir>] [--json <report.json>]

Run it where the Emscripten tools are on the path (emsdk_env.sh).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
BUILD = os.path.join(REPO, 'tools', 'build')


def unpack(archive, into):
    """Unpack an archive without its top directory; refuse a path that leaves it."""
    os.makedirs(into)
    root = os.path.realpath(into)
    with tarfile.open(archive) as bundle:
        for member in bundle:
            parts = member.name.split('/', 1)
            if len(parts) < 2 or not parts[1]:
                continue
            member.name = parts[1]
            destination = os.path.realpath(os.path.join(root, member.name))
            if destination != root and not destination.startswith(root + os.sep):
                raise SystemExit('the archive holds a path outside itself: %s' % member.name)
            if member.issym() or member.islnk():
                link = os.path.realpath(os.path.join(os.path.dirname(destination), member.linkname))
                if not link.startswith(root + os.sep):
                    continue
            bundle.extract(member, root)


def last_lines(text, count=6):
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[-count:]


def main():
    parser = argparse.ArgumentParser(description='Try the build recipe on a core.')
    parser.add_argument('core')
    parser.add_argument('archive')
    parser.add_argument('game')
    parser.add_argument('--directory', default='.')
    parser.add_argument('--makefile')
    parser.add_argument('--argument', action='append', default=[])
    parser.add_argument('--system', action='append', default=[])
    parser.add_argument('--late-port', default='0')
    parser.add_argument('--frames', default='3000')
    parser.add_argument('--seeds', default='1,2')
    parser.add_argument('--work', default=os.path.expanduser('~/cores/work'))
    parser.add_argument('--host', default=os.path.join(os.path.dirname(REPO), 'libretrolab'))
    parser.add_argument('--json')
    arguments = parser.parse_args()

    report = {'id': arguments.core, 'archive': os.path.basename(arguments.archive), 'game': os.path.basename(arguments.game)}
    tree = os.path.join(arguments.work, 'build', 'try', arguments.core)
    out = os.path.join(arguments.work, 'out', 'try', arguments.core)
    for folder in (tree, out):
        if os.path.exists(folder):
            shutil.rmtree(folder)
    os.makedirs(out)
    unpack(arguments.archive, tree)

    # ---- the library --------------------------------------------------------
    gather = os.path.join(BUILD, 'gather_objects.sh')
    library = 'lib%s_libretro.a' % arguments.core
    command = ['emmake', 'make']
    if arguments.makefile:
        command += ['-f', arguments.makefile]
    command += ['platform=emscripten', 'STATIC_LINKING=0'] + arguments.argument
    command += ['GIT_VERSION=" try"', 'LD=%s' % gather, 'CC_LINK=%s' % gather, 'TARGET=%s' % library, '-j8']
    started = time.time()
    made = subprocess.run(command, cwd=os.path.join(tree, arguments.directory), capture_output=True, text=True)
    report['compile_seconds'] = round(time.time() - started, 1)
    archive_path = os.path.join(tree, arguments.directory, library)
    report['compiles'] = made.returncode == 0 and os.path.exists(archive_path)
    if not report['compiles']:
        report['compile_error'] = last_lines(made.stdout + made.stderr)

    # ---- the module ---------------------------------------------------------
    module = os.path.join(out, '%s_rl.mjs' % arguments.core)
    if report['compiles']:
        environment = dict(os.environ, RL_HOST_DIR=os.path.join(arguments.host, 'host'))
        for extra in ([], ['-sUSE_ZLIB=1']):
            linked = subprocess.run([os.path.join(BUILD, 'link_module.sh'), archive_path, module] + extra,
                                    capture_output=True, text=True, env=environment)
            if linked.returncode == 0:
                report['links'] = True
                report['link'] = extra
                break
        else:
            report['links'] = False
            report['link_error'] = [line for line in (linked.stdout + linked.stderr).splitlines()
                                    if 'undefined symbol' in line or 'error' in line.lower()][:8]
    if report.get('links'):
        report['wasm_bytes'] = os.path.getsize(module[:-4] + '.wasm')

    # ---- the checks ---------------------------------------------------------
    if report.get('links'):
        system = [value for path in arguments.system for value in ('--system', path)]
        headless = subprocess.run(
            ['node', os.path.join(arguments.host, 'tests', 'headless.mjs'), module, arguments.game,
             '--frames', '600', '--short-lived-states'] + system, capture_output=True, text=True)
        lines = [line.strip() for line in headless.stdout.splitlines()]
        report['headless'] = {
            'first_line': lines[0] if lines else '',
            'ok': sum(1 for line in lines if line.startswith('ok')),
            'failed': [line[5:].strip() for line in lines if line.startswith('FAIL')],
            'costs': next((line for line in lines if line.startswith('costs:')), ''),
            'unknown_requests': re.findall(r'(\w+) \[unknown\]', headless.stdout),
        }
        if headless.returncode != 0 and not lines:
            report['headless']['error'] = last_lines(headless.stderr)
        determinism = subprocess.run(
            ['node', os.path.join(arguments.host, 'tests', 'determinism.mjs'), module, arguments.game,
             '--frames', arguments.frames, '--seeds', arguments.seeds, '--late-port', arguments.late_port] + system,
            capture_output=True, text=True)
        lines = [line.strip() for line in determinism.stdout.splitlines()]
        report['determinism'] = {
            'ok': sum(1 for line in lines if line.startswith('ok')),
            'failed': sum(1 for line in lines if line.startswith('FAIL')),
            'what_differs': [line for line in lines if line.startswith('states that differ')],
            'costs': next((line for line in lines if line.startswith('costs:')), ''),
            'notes': [line for line in lines if line.startswith(('start:', 'starting state:', 'reset:'))],
        }
        if determinism.returncode != 0 and not lines:
            report['determinism']['error'] = last_lines(determinism.stderr)

    if arguments.json:
        with open(arguments.json, 'w', encoding='utf-8') as handle:
            json.dump(report, handle, indent=2)
            handle.write('\n')
    print(json.dumps(report))
    shutil.rmtree(tree, ignore_errors=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
