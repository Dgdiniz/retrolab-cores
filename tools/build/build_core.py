#!/usr/bin/env python3
"""Build one core from its manifest, with one command.

Reads cores/<id>/manifest.yaml and does, in a fresh directory each time:

  1. fetch the source archive of the commit to build (kept in a local
     cache, checked against the SHA-256 the lock records), and the archive
     of each submodule the manifest lists. With a mirror, the commit is the
     mirror's: the original's commit with our changes as commits on top, as
     many as the manifest says, which GitHub confirms when it holds both,
     and git otherwise; without one, it is the original's;
  2. unpack them and apply the manifest's patches, in order (a change not
     yet on a mirror);
  3. compile the core as a library with what the project ships: its
     makefile, gathering the objects where the makefile would link, or its
     CMake files, building the library target the manifest names;
  4. link the library with the host into one module, with the files of
     the source the core reads from its system folder when the manifest
     names some (build: system_files:);
  5. list what the module imports and compare with the manifest;
  6. run the checks, with the game the manifest names when it names one
     that is free to run (a file, or a script of ours that writes one);
  7. write the artifact: the module, a report, the patches applied and the
     source archives it was built from.

A manifest names the original (origin: repository and commit) and, when the
core has one, its mirror (mirror: repository, branch, commit, and the number
of our commits on top of the original's). A repository on GitHub is named
owner/name; one on another host has the host before it, as in
codeberg.org/owner/name.

When the original and its mirror are both on GitHub, GitHub's comparison
counts our commits and the original's left out. When either is on another
host, the build fetches both histories into a local repository kept beside
the archives (--work, git/) and git counts them: an original and a mirror on
two hosts are in no one repository a service could compare, and Codeberg
compares two commits only in a repository whose pull requests are open.

usage: build_core.py <core id> [--work <dir>] [--host <libretrolab dir>]
                     [--jobs N] [--record] [--keep-tree] [--as-origin]

Run it where the Emscripten tools are on the path (emsdk_env.sh).

--work is where archives, trees and artifacts go (default: ~/cores/work).

The manifest says what to build; cores/<id>/lock.json says what a build of
it must find: the SHA-256 of each source archive, the toolchain, and the
list of what the module imports. A build that finds something else stops.
--record writes the lock from this build, for a first build or after a
change that was meant.

A core's makefile may write the commit it was built from into the core
(GIT_VERSION), and the time of that commit is the compile time: a build from
a mirror names the mirror's commit. --as-origin builds the mirror's tree
naming the original's commit and its time instead, so that a mirror whose
commits are a set of patches gives the module those patches gave on the
original. It is for comparing; a module the factory publishes names the
commit it was built from.

A core that draws with the graphics card (build: gpu: true) is linked with
the host's WebGL 2 side, which gives it OpenGL ES 3.0 on a canvas of the
page's. Its own options say which renderer it uses.

The compile step runs the core's own makefile or CMake files and scripts: it
is given no credential and nothing of this repository but the script that
gathers the objects.

A project may read its own revision from git, which an archive does not hold.
One that says how a packed source names it reads it from files at the root of
the source: the manifest gives them (build: tree_files:, each a path in the
tree and the words of the file, in which {commit} stands for the commit the
core is built from), and the build writes them before it compiles.

A core that writes its source files' names into its code (__FILE__, in the
messages it logs) would carry the folder it was built in, another at each
build. The compiler options of a manifest (build: compile:) may name that
folder as {tree}, for the option that has the compiler write another name in
its place: -ffile-prefix-map={tree}=<name>.

A core may need files of its own source in its system folder: a free BIOS,
the configurations of the machines it emulates, its databases. The manifest
names them (build: system_files:, each a path in the source and where it
goes in the system folder), and the link puts them in the module, in the
folder given to the core as its system directory, so the module carries
them and its record covers them.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))

# The system directory a core is given by what drives the host: RetroLab's
# hosted emulator, and the host's own wrapper and tests. A core's system
# files are put there in its module.
SYSTEM_DIR = '/rl/system'

# The hosts besides GitHub a repository may be on: where each serves the
# archive of a commit, and where git fetches from. Codeberg's archive of a
# commit is, byte for byte, what git archive and then gzip -n make of it.
HOSTS = {
    'codeberg.org': {
        'archive': 'https://codeberg.org/%s/archive/%s.tar.gz',
        'git': 'https://codeberg.org/%s.git',
    },
}


def host_of(repository):
    """The host a repository is on, and its owner/name there: owner/name is
    on GitHub, host/owner/name on that host."""
    parts = repository.split('/')
    if len(parts) == 2 and all(parts):
        return 'github.com', repository
    if len(parts) == 3 and parts[0] in HOSTS and all(parts):
        return parts[0], '%s/%s' % (parts[1], parts[2])
    raise SystemExit('a repository is named owner/name on GitHub, or host/owner/name on %s: %s'
                     % (' or '.join(sorted(HOSTS)), repository))


def git_url_of(repository):
    host, name = host_of(repository)
    if host == 'github.com':
        return 'https://github.com/%s.git' % name
    return HOSTS[host]['git'] % name


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def run(command, **options):
    """Run a command; stop the build with its output when it fails."""
    result = subprocess.run(command, capture_output=True, text=True, **options)
    if result.returncode != 0:
        sys.stderr.write(result.stdout[-4000:])
        sys.stderr.write(result.stderr[-4000:])
        raise SystemExit('failed: %s' % ' '.join(str(part) for part in command))
    return result.stdout


def fetch_archive(repository, commit, cache):
    """The archive of one commit, as the hosting service makes it."""
    os.makedirs(cache, exist_ok=True)
    target = os.path.join(cache, '%s-%s.tar.gz' % (repository.replace('/', '__'), commit[:12]))
    if not os.path.exists(target):
        host, name = host_of(repository)
        with open(target + '.part', 'wb') as handle:
            if host == 'github.com':
                result = subprocess.run(['gh', 'api', 'repos/%s/tarball/%s' % (name, commit)], stdout=handle)
            else:
                result = subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location', '--retry', '3',
                                         HOSTS[host]['archive'] % (name, commit)], stdout=handle)
        if result.returncode != 0:
            os.remove(target + '.part')
            raise SystemExit('could not fetch %s at %s' % (repository, commit))
        os.replace(target + '.part', target)
    return target


def counted_by_git(origin, mirror, histories):
    """Our commits on top of the original's, and the original's left out, as
    git counts them in a local repository that holds both histories. Each
    commit is fetched from the host its repository is on, with the history
    behind it; one already there is not fetched again. A repository that
    asks for a password is one that is not there: git is told not to ask."""
    store = os.path.join(histories, '%s.git' % origin['repository'].replace('/', '__'))
    if not os.path.exists(store):
        run(['git', 'init', '--quiet', '--bare', store])
    for side in (origin, mirror):
        commit = side['commit']
        present = subprocess.run(['git', '-C', store, 'cat-file', '-e', commit + '^{commit}'], capture_output=True)
        if present.returncode != 0:
            run(['git', '-C', store, 'fetch', '--quiet', '--no-tags', git_url_of(side['repository']),
                 '%s:refs/commits/%s' % (commit, commit)], env=dict(os.environ, GIT_TERMINAL_PROMPT='0'))

    def count(since, until):
        return int(run(['git', '-C', store, 'rev-list', '--count', '%s..%s' % (since, until)]))
    return count(origin['commit'], mirror['commit']), count(mirror['commit'], origin['commit'])


def mirror_distance(origin, mirror, histories):
    """How far the mirror's commit is from the original's: our commits on
    top, and commits of the original left out. A mirror must leave none out
    and carry as many as its manifest says. GitHub counts when it holds both,
    git otherwise."""
    if host_of(origin['repository'])[0] == host_of(mirror['repository'])[0] == 'github.com':
        answer = run(['gh', 'api', 'repos/%s/compare/%s...%s' % (mirror['repository'], origin['commit'], mirror['commit']),
                      '--jq', '[.ahead_by, .behind_by] | @tsv'])
        ahead, behind = (int(part) for part in answer.split())
    else:
        ahead, behind = counted_by_git(origin, mirror, histories)
    if behind != 0 or ahead != mirror.get('changes', 0):
        raise SystemExit('the mirror %s at %s is %d commits ahead of the original and %d behind; '
                         'the manifest says %d ahead and none behind'
                         % (mirror['repository'], mirror['commit'][:7], ahead, behind, mirror.get('changes', 0)))
    return {'ahead_by': ahead, 'behind_by': behind}


def commit_time_of(archive):
    """The time of the commit an archive was made from: the hosting service
    gives every file in the archive that time."""
    with tarfile.open(archive) as bundle:
        for member in bundle:
            if member.isfile():
                return int(member.mtime)
    return 0


def unpack(archive, into):
    """Unpack an archive without its top directory; refuse a path that leaves it."""
    os.makedirs(into, exist_ok=True)
    root = os.path.realpath(into)
    with tarfile.open(archive) as bundle:
        for member in bundle:
            parts = member.name.split('/', 1)
            if len(parts) < 2 or not parts[1]:
                continue
            member.name = parts[1]
            destination = os.path.realpath(os.path.join(root, member.name))
            if destination != root and not destination.startswith(root + os.sep):
                raise SystemExit('the archive %s holds a path outside itself: %s' % (archive, member.name))
            if member.issym() or member.islnk():
                link = os.path.realpath(os.path.join(os.path.dirname(destination), member.linkname))
                if not link.startswith(root + os.sep):
                    continue
            bundle.extract(member, root)


def system_file_arguments(entries, tree):
    """The link's arguments that put a core's system files in its module:
    each entry's path in the source tree (a file or a folder), at its path in
    the system folder. A path that leaves the tree or the system folder, or
    names nothing, stops the build. Emscripten orders the files it embeds by
    their place in the module, so the module does not depend on the order
    the tree lists them in."""
    root = os.path.realpath(tree)
    arguments = []
    for entry in entries:
        source = os.path.realpath(os.path.join(root, entry['from']))
        if source == root or not source.startswith(root + os.sep):
            raise SystemExit('a system file is outside the source tree: %s' % entry['from'])
        if not os.path.exists(source):
            raise SystemExit('the source holds no %s' % entry['from'])
        target = entry['to']
        parts = target.split('/')
        if target.startswith('/') or any(part in ('', '.', '..') for part in parts):
            raise SystemExit('a system file goes to a path outside the system folder: %s' % target)
        # Emscripten splits an argument at its @; an @ in a name is written twice.
        arguments += ['--embed-file', '%s@%s/%s' % (source.replace('@', '@@'), SYSTEM_DIR, target.replace('@', '@@'))]
    return arguments


def write_tree_files(entries, tree, commit):
    """Write the files a packed source of the project is expected to hold,
    each at its path in the tree. A path that leaves the tree, or that the
    source already holds, stops the build: these are files the project leaves
    to whoever packs it, never a change to it."""
    root = os.path.realpath(tree)
    for path, words in sorted(entries.items()):
        target = os.path.realpath(os.path.join(root, path))
        if not target.startswith(root + os.sep):
            raise SystemExit('a file to write is outside the source tree: %s' % path)
        if os.path.lexists(target):
            raise SystemExit('the source already holds %s' % path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, 'w', encoding='utf-8') as handle:
            handle.write(str(words).replace('{commit}', commit))


class Lock:
    """What a build of this manifest must find, kept beside it."""

    def __init__(self, path, record):
        self.path = path
        self.record = record
        self.found = {}
        self.expected = {}
        if os.path.exists(path):
            with open(path, encoding='utf-8') as handle:
                self.expected = json.load(handle)

    def check(self, key, measured, what):
        self.found[key] = measured
        if self.record:
            return
        if key not in self.expected:
            raise SystemExit('the lock records no %s: run once with --record and review the lock' % what)
        if self.expected[key] != measured:
            raise SystemExit('%s differs: the lock records %s and this build found %s' % (
                what, json.dumps(self.expected[key])[:200], json.dumps(measured)[:200]))

    def save(self):
        if not self.record:
            return False
        with open(self.path, 'w', encoding='utf-8') as handle:
            json.dump(self.found, handle, indent=2, sort_keys=True)
            handle.write('\n')
        return True


def imports_of(wasm):
    script = (
        "const fs=require('fs');const m=new WebAssembly.Module(fs.readFileSync(process.argv[1]));"
        "console.log(JSON.stringify(WebAssembly.Module.imports(m).map(i=>i.module+'.'+i.name).sort()))"
    )
    return json.loads(run(['node', '-e', script, wasm]))


def main():
    parser = argparse.ArgumentParser(description='Build one core from its manifest.')
    parser.add_argument('core')
    parser.add_argument('--work', default=os.path.expanduser('~/cores/work'))
    parser.add_argument('--host', default=os.path.join(os.path.dirname(REPO), 'libretrolab'))
    parser.add_argument('--jobs', type=int, default=8)
    parser.add_argument('--record', action='store_true')
    parser.add_argument('--keep-tree', action='store_true')
    parser.add_argument('--as-origin', action='store_true')
    arguments = parser.parse_args()

    manifest_path = os.path.join(REPO, 'cores', arguments.core, 'manifest.yaml')
    with open(manifest_path, encoding='utf-8') as handle:
        manifest = yaml.safe_load(handle)
    if manifest.get('id') != arguments.core:
        raise SystemExit('the manifest in cores/%s names another core: %s' % (arguments.core, manifest.get('id')))
    origin = manifest['origin']
    mirror = manifest.get('mirror')
    built_from = mirror or origin
    build = manifest['build']
    patches = manifest.get('patches') or []
    lock = Lock(os.path.join(REPO, 'cores', arguments.core, 'lock.json'), arguments.record)
    started = time.time()

    # ---- 1. the source ------------------------------------------------------
    cache = os.path.join(arguments.work, 'dl')
    commit = built_from['commit']
    distance = mirror_distance(origin, mirror, os.path.join(arguments.work, 'git')) if mirror else None
    if arguments.as_origin and not mirror:
        raise SystemExit('--as-origin needs a manifest that names a mirror')
    archive = fetch_archive(built_from['repository'], commit, cache)
    lock.check('source', sha256_of(archive), 'SHA-256 of the source archive')
    sources = [archive]
    submodule_archives = []
    for submodule in origin.get('submodules') or []:
        sub_archive = fetch_archive(submodule['repository'], submodule['commit'], cache)
        lock.check('source:%s' % submodule['path'], sha256_of(sub_archive),
                   'SHA-256 of the archive of %s' % submodule['path'])
        submodule_archives.append((submodule['path'], sub_archive))
        sources.append(sub_archive)

    # ---- 2. the tree, with our patches --------------------------------------
    os.makedirs(os.path.join(arguments.work, 'build'), exist_ok=True)
    tree = tempfile.mkdtemp(prefix='%s-%s-' % (arguments.core, commit[:7]), dir=os.path.join(arguments.work, 'build'))
    unpack(archive, tree)
    for path, sub_archive in submodule_archives:
        unpack(sub_archive, os.path.join(tree, path))
    applied = []
    for patch in patches:
        patch_path = os.path.join(REPO, patch)
        with open(patch_path, 'rb') as handle:
            run(['patch', '-p1', '--no-backup-if-mismatch'], cwd=tree, stdin=handle)
        applied.append({'file': patch, 'sha256': sha256_of(patch_path)})

    # ---- 3. the core, as a library ------------------------------------------
    gather = os.path.join(HERE, 'gather_objects.sh')
    directory = os.path.join(tree, build.get('directory', '.'))
    system = build.get('system', 'make')
    # A core may write the time it was compiled into itself (__DATE__,
    # __TIME__). The compiler is told the time of the commit instead, so the
    # same source gives the same bytes whenever it is built.
    named = origin['commit'] if arguments.as_origin else commit
    tree_files = build.get('tree_files') or {}
    write_tree_files(tree_files, tree, named)
    named_archive = fetch_archive(origin['repository'], named, cache) if arguments.as_origin else archive
    source_time = commit_time_of(named_archive)
    compile_environment = dict(os.environ, SOURCE_DATE_EPOCH=str(source_time))
    # Emscripten adds what EMCC_CFLAGS holds to every compile and link: one
    # left in the terminal would change a build in silence. The compiler
    # options a core needs beyond its makefile's (build: compile:) are given
    # this way, and only those. The folder of this build has a name of its
    # own, so the options that name it ({tree}) count for the build's identity
    # as the manifest writes them.
    compile_environment.pop('EMCC_CFLAGS', None)
    if build.get('compile'):
        compile_environment['EMCC_CFLAGS'] = ' '.join(
            option.replace('{tree}', os.path.realpath(tree)) for option in build['compile'])
    # Emscripten ships some libraries as ports, which the first build that
    # names one fetches and builds into the compiler's cache. A core whose own
    # sources include a port's headers when they compile names the port in its
    # manifest, and a fresh toolchain builds it first: otherwise the build
    # would work only where an earlier build had left the port in the cache.
    for port in build.get('ports') or []:
        run(['embuilder', 'build', port])
    compile_started = time.time()
    if system == 'make':
        command = ['emmake', 'make']
        if build.get('makefile'):
            command += ['-f', build['makefile']]
        command += list(build.get('arguments') or [])
        command += [
            'GIT_VERSION=" %s"' % named[:7],
            'LD=%s' % gather,
            'CC_LINK=%s' % gather,
            'TARGET=%s' % build['library'],
            '-j%d' % arguments.jobs,
        ]
        run(command, cwd=directory, env=compile_environment)
        library = os.path.join(directory, build['library'])
    elif system == 'cmake':
        # Out of the source tree, so the project's files stay as unpacked.
        objects = os.path.join(tree, '_rl_build')
        run(['emcmake', 'cmake', '-S', directory, '-B', objects, '-DCMAKE_BUILD_TYPE=Release']
            + list(build.get('arguments') or []), env=compile_environment)
        run(['cmake', '--build', objects, '--target', build['target'], '--parallel', str(arguments.jobs)],
            env=compile_environment)
        library = os.path.join(objects, build['library'])
    else:
        raise SystemExit('the manifest names a build system this script does not know: %s' % system)
    compile_seconds = time.time() - compile_started
    if not os.path.exists(library):
        raise SystemExit('the build left no %s' % build['library'])

    # ---- 4. the module ------------------------------------------------------
    toolchain = run(['emcc', '--version']).splitlines()[0]
    lock.check('toolchain', toolchain, 'toolchain')
    # The last commit that changed the host: a change elsewhere in that
    # repository does not make another build.
    host_commit = run(['git', 'log', '-1', '--format=%H', '--', 'host'], cwd=arguments.host).strip()
    host_dirty = bool(run(['git', 'status', '--porcelain', 'host'], cwd=arguments.host).strip())
    header_sha = sha256_of(os.path.join(arguments.host, 'host', 'include', 'libretro.h'))
    # A manifest with a makefile keeps the identity it had before this script
    # knew another build system.
    built_with = [build.get('arguments'), build.get('link')]
    if system != 'make':
        built_with += [system, build.get('target')]
    if build.get('ports'):
        built_with += ['ports', sorted(build['ports'])]
    if build.get('compile'):
        built_with += ['compile', build['compile']]
    if build.get('gpu'):
        built_with += ['gpu']
    if tree_files:
        built_with += ['tree_files', sorted(tree_files.items())]
    system_files = build.get('system_files') or []
    if system_files:
        built_with += ['system_files', [[entry['from'], entry['to']] for entry in system_files]]
    if arguments.as_origin:
        built_with += ['named', named, source_time]
    identity = hashlib.sha256(json.dumps([
        commit, [entry['sha256'] for entry in applied], host_commit, header_sha, toolchain,
    ] + built_with).encode()).hexdigest()[:10]
    build_id = '%s-p%d-%s' % (commit[:7], len(applied), identity)
    out = os.path.join(arguments.work, 'out', arguments.core, build_id)
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(out)
    module = os.path.join(out, '%s_rl.mjs' % arguments.core)
    link_environment = dict(os.environ, RL_HOST_DIR=os.path.join(arguments.host, 'host'))
    link_environment.pop('EMCC_CFLAGS', None)
    run([os.path.join(HERE, 'link_module.sh'), library, module] + (['--gpu'] if build.get('gpu') else [])
        + list(build.get('link') or []) + system_file_arguments(system_files, tree), env=link_environment)
    wasm = module[:-4] + '.wasm'

    # ---- 5. what the module imports -----------------------------------------
    imports = imports_of(wasm)
    lock.check('imports', imports, 'list of what the module imports')

    # ---- 6. the checks ------------------------------------------------------
    checks = []
    test = manifest.get('test') or {}
    game_path = None
    if test.get('generator'):
        # A game of our own, written by a script in the host's repository.
        game_path = os.path.join(out, test['name'])
        run([sys.executable, os.path.join(arguments.host, test['generator']), game_path])
    elif test.get('game'):
        game_path = os.path.join(arguments.host, test['game'])
    if game_path:
        headless = subprocess.run(
            ['node', os.path.join(arguments.host, 'tests', 'headless.mjs'), module, game_path,
             '--frames', str(test.get('frames', 600)), '--short-lived-states',
             '--json', os.path.join(out, 'headless.json')],
            capture_output=True, text=True)
        lines = [line.strip() for line in headless.stdout.splitlines() if line.strip().startswith(('ok', 'FAIL'))]
        checks.append({'name': 'headless', 'passed': headless.returncode == 0 and not any(line.startswith('FAIL') for line in lines), 'lines': lines})
        wrapper = subprocess.run(
            ['node', '--test', os.path.join(arguments.host, 'tests', 'hosted-core.test.mjs')],
            capture_output=True, text=True, env=dict(os.environ, RL_MODULE=module, RL_GAME=game_path))
        summary = [line[2:] for line in wrapper.stdout.splitlines() if line.startswith(('# pass', '# fail', '# skipped'))]
        checks.append({'name': 'wrapper', 'passed': wrapper.returncode == 0, 'lines': summary})
        determinism = subprocess.run(
            ['node', os.path.join(arguments.host, 'tests', 'determinism.mjs'), module, game_path,
             '--frames', str(test.get('determinism_frames', 3000)), '--seeds', '1,2',
             '--late-port', str(test.get('late_port', 1)), '--json', os.path.join(out, 'determinism.json')]
            + (['--draw-again'] if manifest.get('draw_frames_run_again') else []),
            capture_output=True, text=True)
        lines = [line.strip() for line in determinism.stdout.splitlines() if line.strip().startswith(('ok', 'FAIL', 'costs', 'start', 'reset'))]
        checks.append({'name': 'determinism', 'passed': determinism.returncode == 0, 'lines': lines})
    else:
        checks.append({'name': 'none', 'passed': None, 'lines': ['the manifest names no game free to run: only the build was checked']})

    # ---- 7. the artifact ----------------------------------------------------
    os.makedirs(os.path.join(out, 'source'))
    for source in sources:
        shutil.copy2(source, os.path.join(out, 'source', os.path.basename(source)))
    for entry in applied:
        shutil.copy2(os.path.join(REPO, entry['file']), os.path.join(out, 'source', os.path.basename(entry['file'])))
    tree_bytes = int(run(['du', '-sb', tree]).split()[0])
    report = {
        'id': arguments.core,
        'build_id': build_id,
        'origin': {'repository': origin['repository'], 'commit': origin['commit'],
                   'submodules': origin.get('submodules') or []},
        'mirror': dict(repository=mirror['repository'], branch=mirror.get('branch'), commit=mirror['commit'],
                       **distance) if mirror else None,
        'lock': lock.found,
        'patches': applied,
        'host': {'commit': host_commit, 'uncommitted_changes': host_dirty, 'libretro_h_sha256': header_sha},
        'toolchain': toolchain,
        'build_system': system,
        'named_commit': named,
        'source_date_epoch': source_time,
        'draw_frames_run_again': bool(manifest.get('draw_frames_run_again')),
        'arguments': build.get('arguments') or [],
        'compile': build.get('compile') or [],
        'tree_files': tree_files,
        'link': build.get('link') or [],
        'gpu': bool(build.get('gpu')),
        'system_files': system_files,
        'module': {'file': os.path.basename(module), 'bytes': os.path.getsize(module), 'sha256': sha256_of(module)},
        'wasm': {'file': os.path.basename(wasm), 'bytes': os.path.getsize(wasm), 'sha256': sha256_of(wasm)},
        'imports': imports,
        'license': manifest.get('license'),
        'checks': checks,
        'cost': {'compile_seconds': round(compile_seconds, 1), 'total_seconds': round(time.time() - started, 1),
                 'tree_bytes': tree_bytes},
    }
    with open(os.path.join(out, 'report.json'), 'w', encoding='utf-8') as handle:
        json.dump(report, handle, indent=2)
        handle.write('\n')

    if lock.save():
        print('lock written: cores/%s/lock.json' % arguments.core)

    if not arguments.keep_tree:
        shutil.rmtree(tree)

    failed = [check['name'] for check in checks if check['passed'] is False]
    print('%s %s: wasm %d bytes, %d imports, compiled in %.0f s, %s' % (
        arguments.core, build_id, report['wasm']['bytes'], len(imports), compile_seconds,
        'checks failed: %s' % ', '.join(failed) if failed else 'checks: %s' % ', '.join(
            '%s %s' % (check['name'], 'passed' if check['passed'] else 'not run') for check in checks)))
    print(out)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
