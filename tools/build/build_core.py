#!/usr/bin/env python3
"""Build one core from its manifest, with one command.

Reads cores/<id>/manifest.yaml and does, in a fresh directory each time:

  1. fetch the source archive of the commit to build (kept in a local
     cache, checked against the SHA-256 the lock records), and the archive
     of each submodule the manifest lists. With a mirror, the commit is the
     mirror's: the original's commit with our changes as commits on top, as
     many as the manifest says, which GitHub confirms when it holds both,
     and git otherwise; without one, it is the original's;
  2. unpack them, find the core's licence among them (license: files:) and
     apply the manifest's patches, in order (a change not yet on a mirror);
  3. compile the core as a library with what the project ships: its
     makefile, gathering the objects where the makefile would link, or its
     CMake files, building the library target the manifest names;
  4. link the library with the host into one module, with the files of
     the source the core reads from its system folder when the manifest
     names some (build: system_files:);
  5. list what the module imports and compare with the lock, and the
     JavaScript the core brings and compare with what the manifest names of
     it (javascript:);
  6. run the checks, with the game the manifest names when it names one
     that is free to run (a file, or a script of ours that writes one);
  7. write the artifact: the module, the core's licence, a report, the list
     of the source's files the compiler read, the patches applied and the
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
                     [--trial <git working tree> --original <commit>]

Run it where the Emscripten tools are on the path (emsdk_env.sh).

--work is where archives, trees and artifacts go (default: ~/cores/work).

The manifest says what to build; cores/<id>/lock.json says what a build of
it must find: the SHA-256 of each source archive, the toolchain, and the
names of what the module imports. A build that finds something else stops.
--record writes the lock from this build, for a first build or after a
change that was meant.

A core's makefile may write the commit it was built from into the core
(GIT_VERSION), and the time of that commit is the compile time: a build from
a mirror names the mirror's commit. --as-origin builds the mirror's tree
naming the original's commit and its time instead, so that a mirror whose
commits are a set of patches gives the module those patches gave on the
original. It is for comparing; a module the factory publishes names the
commit it was built from.

--trial builds a commit nobody has published: the one checked out in a local
working tree, which carries our changes on top of --original, a commit of
the original project (tools/update/try_update.py makes it, from the newest
one). The rest of the recipe is the manifest's. The submodules are the ones
that commit names; one the manifest marks kept: true is no submodule of the
project itself (a library it finds elsewhere, or a submodule's own), so its
commit stays the manifest's. The lock is not written and stops nothing: what
the trial finds otherwise goes to its report. Its build id says -try-, so
that it is never taken for a build the factory publishes.

Beside each compile the compiler is asked, apart, which files it reads
(files_read.py): the compile itself is run as the core's own makefile asks
for it, with nothing added. compiled.json in the artifact lists the files of
the source among them, sources and headers: it is how the weekly update
tells a change of the original that reaches a build of ours from one that
does not. The options the source was compiled with are kept as well, in the
report and in the lock: a makefile may leave one out in silence, by a test
of the compiler that fails, and a build whose options are not the lock's
stops.

A core's C or C++ can carry JavaScript, which runs with the page's powers. The
link writes down what it was given of it (javascript_linked.py), and a build
that brings a piece the manifest does not name stops and shows it;
javascript.py says how a manifest names one. The lock holds none of it, so
--record takes none: a person reads each piece and writes what it is for.

A core that draws with the graphics card (build: gpu: true) is linked with
the host's WebGL 2 side, which gives it OpenGL ES 3.0 on a canvas of the
page's. Its own options say which renderer it uses.

The compile step runs the core's own makefile or CMake files and scripts: it
is given no credential and nothing of this repository but the script that
gathers the objects.

An emulator that is no libretro core (build: kind: standalone; standalone.py)
is built by the same steps with another end: its own CMake files link the
module, which is not linked with the host. The manifest names the tools it is
built with (tools:, installed by the first build, toolchain.py), the libraries
its own script builds before it and the archives that script would download
(libraries:), the files that are the build (files:), the functions the app
calls (exports:), and the archive the app takes them in (package:).

A project may read its own revision from git, which an archive does not hold.
One that says how a packed source names it reads it from files at the root of
the source: the manifest gives them (build: tree_files:, each a path in the
tree and the words of the file, in which {commit} stands for the commit the
core is built from), and the build writes them before it compiles.

A core that writes its source files' names into its code (__FILE__, in the
messages it logs) would carry the folder it was built in, another at each
build. The compiler options of a manifest (build: compile:) may name that
folder as {tree}, for the option that has the compiler write another name in
its place: -ffile-prefix-map={tree}=<name>. The link's options (build: link:)
may name it too, for a file of the source that goes in the module there:
--js-library {tree}/<path>.

A core may need files of its own source in its system folder: a free BIOS,
the configurations of the machines it emulates, its databases. The manifest
names them (build: system_files:, each a path in the source and where it
goes in the system folder), and the link puts them in the module, in the
folder given to the core as its system directory, so the module carries
them and its record covers them.
"""
import argparse
import collections
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

import yaml

import downloads
import javascript
import standalone
import toolchain
from downloads import sha256_of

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


def licence_files(licence, tree):
    """The core's licence, as its source holds it: the files the manifest
    names. Most licences let a module be passed on only with their own words
    beside it, so a build stops when the manifest names none, and when one it
    names is not in the source or says nothing."""
    root = os.path.realpath(tree)
    paths = (licence or {}).get('files') or []
    if not paths:
        raise SystemExit("the manifest does not say which files of the source are the core's licence (license: files:)")
    for path in paths:
        source = os.path.realpath(os.path.join(root, path))
        if not source.startswith(root + os.sep) or not os.path.isfile(source) or os.path.getsize(source) == 0:
            raise SystemExit("the source holds no %s, which the manifest says is the core's licence" % path)
    return paths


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


# The words of a compile that shape its code. The others say where it finds
# its files, what it defines and what it warns of.
SHAPING = ('-O', '-f', '-m', '-g', '-std=', '-pthread', '-DNDEBUG')


def compiles_of(lists, tree):
    """What files_read.py kept of each compile: the words of its command, and
    the files of the source it read, by their paths in the tree (each source
    and each header); None for one that gave no answer."""
    root = os.path.realpath(tree)
    found = []
    for name in sorted(os.listdir(lists)):
        with open(os.path.join(lists, name), encoding='utf-8', errors='surrogateescape') as handle:
            kept = json.loads(handle.readline())
            answer = handle.read()
        files = set()
        # A line in a makefile's words for each source: "x.o: x.c x.h".
        for line in answer.replace('\\\n', ' ').splitlines():
            for word in re.findall(r'(?:\\.|[^\s\\])+', line.partition(': ')[2]):
                path = os.path.realpath(os.path.join(kept['folder'], re.sub(r'\\(.)', r'\1', word)))
                if path.startswith(root + os.sep):
                    files.add(os.path.relpath(path, root))
        found.append((kept['command'], files if kept['answered'] else None))
    return found


def compile_options(compiles, tree):
    """The options that shaped the code, and how many compiles had each set.
    A compile that read no file of the source is a makefile's test of the
    compiler, and is not counted."""
    root = os.path.realpath(tree)
    counted = {}
    for command, files in compiles:
        if not files:
            continue
        options = []
        words = iter(command[1:])
        for word in words:
            if word == '-mllvm':
                options.append('%s %s' % (word, next(words, '')))
            elif word.startswith(SHAPING):
                options.append(word.replace(root, '{tree}'))
        options = ' '.join(options)
        counted[options] = counted.get(options, 0) + 1
    return counted


def options_apart(before, after):
    """What two answers of compile_options() differ in, in words: each option
    that more compiles have and fewer lack, or the other way round. One file
    more or less in the source is no such difference."""
    def times(counted):
        having = {}
        for options, number in counted.items():
            for word in set(options.split(' ')):
                having[word] = having.get(word, 0) + number
        return having, sum(counted.values())
    (had, all_before), (has, all_after) = times(before), times(after)
    return ['%s: %d of %d compiles, and now %d of %d' % (word, had.get(word, 0), all_before, has.get(word, 0), all_after)
            for word in sorted(had.keys() | has.keys())
            if had.get(word, 0) != has.get(word, 0)
            and all_before - had.get(word, 0) != all_after - has.get(word, 0)]


def trial_sources(folder, original, origin, mirror):
    """What a trial builds, from a local working tree: the original at the
    commit our changes sit on, with the submodules the tree's commit names,
    and that commit in the place of the mirror's."""
    def git(*arguments):
        return run(['git', '-C', folder] + list(arguments)).strip()
    if git('status', '--porcelain', '--untracked-files=no'):
        raise SystemExit('the working tree %s holds changes that are in no commit' % folder)
    commit = git('rev-parse', 'HEAD')
    base = git('rev-parse', original + '^{commit}')
    if git('merge-base', base, commit) != base:
        raise SystemExit('the commit %s is not on top of %s' % (commit[:7], base[:7]))
    submodules = []
    for submodule in origin.get('submodules') or []:
        if submodule.get('kept'):
            submodules.append(submodule)
            continue
        entry = git('ls-tree', commit, submodule['path']).split()
        if len(entry) < 3 or entry[1] != 'commit':
            raise SystemExit('the new source has no submodule at %s: the manifest has to change' % submodule['path'])
        submodules.append(dict(submodule, commit=entry[2]))
    changes = int(git('rev-list', '--count', '%s..%s' % (base, commit)))
    return (dict(origin, commit=base, submodules=submodules),
            {'repository': (mirror or origin)['repository'], 'commit': commit, 'changes': changes})


def archive_of_tree(folder, commit, cache):
    """The archive of a commit of a local repository, laid out as the hosting
    service lays out the archive of one it holds."""
    os.makedirs(cache, exist_ok=True)
    target = os.path.join(cache, 'trial-%s.tar.gz' % commit)
    run(['git', '-C', folder, 'archive', '--format=tar.gz', '--prefix=source-%s/' % commit[:7], '-o', target, commit])
    return target


class Lock:
    """What a build of this manifest must find, kept beside it. A trial's
    stops nothing and is never written: what it finds otherwise is kept in
    `differences`."""

    def __init__(self, path, record, trial=False):
        self.path = path
        self.record = record
        self.trial = trial
        self.found = {}
        self.differences = {}
        self.expected = {}
        if os.path.exists(path):
            with open(path, encoding='utf-8') as handle:
                self.expected = json.load(handle)

    def check(self, key, measured, what, apart=None):
        """`apart` says in words how two values differ, for one too long to be shown whole."""
        self.found[key] = measured
        if self.trial and self.expected.get(key) != measured:
            self.differences[key] = {'lock': self.expected.get(key), 'trial': measured}
        if self.record or self.trial:
            return
        if key not in self.expected:
            raise SystemExit('the lock records no %s: run once with --record and review the lock' % what)
        if self.expected[key] != measured:
            words = '; '.join(apart(self.expected[key], measured)) if apart else ''
            raise SystemExit('%s differs: %s' % (what, words or 'the lock records %s and this build found %s' % (
                json.dumps(self.expected[key])[:200], json.dumps(measured)[:200])))

    def save(self):
        if not self.record:
            return False
        with open(self.path, 'w', encoding='utf-8') as handle:
            json.dump(self.found, handle, indent=2, sort_keys=True)
            handle.write('\n')
        return True


def ports_sources(ports, environment):
    """The archives the compiler fetched its ports from, as its cache keeps them: a port whose code goes in the
    module is part of what the module was built from."""
    if not ports:
        return []
    folder = os.path.join(run(['em-config', 'CACHE'], env=environment).strip(), 'ports')
    return [os.path.join(folder, name) for name in sorted(os.listdir(folder))
            if name.endswith(('.zip', '.tar.gz', '.tar.xz', '.tar.bz2', '.tgz')) and re.split(r'[.\-]', name)[0] in ports]


def imports_of(wasm, script):
    """What a module asks of the page, by the names its script gives them: a
    function of C has one underscore more there, and one whose body is
    JavaScript has its own name. In the module itself the compiler shortens
    them to letters, which are others as soon as one import comes or goes; the
    table that says which is which is in the script."""
    asked = json.loads(run(['node', '-e', (
        "const fs=require('fs');const m=new WebAssembly.Module(fs.readFileSync(process.argv[1]));"
        "console.log(JSON.stringify(WebAssembly.Module.imports(m).map(i=>i.name)))"), wasm]))
    with open(script, encoding='utf-8') as handle:
        tables = re.findall(r'\bwasmImports\s*=\s*\{([^{}]*)\}', handle.read())
    if len(tables) != 1:
        raise SystemExit('%s holds %d tables of what the module imports, not one' % (os.path.basename(script), len(tables)))
    # An entry is short:name, or the name alone when it is not shortened.
    names = {}
    for entry in tables[0].split(','):
        short, _, name = entry.strip().partition(':')
        names[short.strip('"\'')] = name.strip() or short
    unnamed = [short for short in asked if short not in names]
    if unnamed:
        raise SystemExit('%s does not say what the module imports as %s' % (os.path.basename(script), ', '.join(unnamed)))
    return sorted(names[short] for short in asked)


def names_apart(before, after):
    """What came into a list of names, and what left it."""
    before, after = collections.Counter(before), collections.Counter(after)
    return ['+' + name for name in sorted((after - before).elements())] + ['-' + name for name in sorted((before - after).elements())]


def main():
    parser = argparse.ArgumentParser(description='Build one core from its manifest.')
    parser.add_argument('core')
    parser.add_argument('--work', default=os.path.expanduser('~/cores/work'))
    parser.add_argument('--host', default=os.path.join(os.path.dirname(REPO), 'libretrolab'))
    parser.add_argument('--jobs', type=int, default=8)
    parser.add_argument('--record', action='store_true')
    parser.add_argument('--keep-tree', action='store_true')
    parser.add_argument('--as-origin', action='store_true')
    parser.add_argument('--trial', metavar='WORKING_TREE')
    parser.add_argument('--original', metavar='COMMIT')
    arguments = parser.parse_args()
    if bool(arguments.trial) != bool(arguments.original):
        parser.error('--trial and --original go together')
    if arguments.trial and (arguments.record or arguments.as_origin):
        parser.error('a trial records no lock, and names the commit it is built from')

    manifest_path = os.path.join(REPO, 'cores', arguments.core, 'manifest.yaml')
    with open(manifest_path, encoding='utf-8') as handle:
        manifest = yaml.safe_load(handle)
    if manifest.get('id') != arguments.core:
        raise SystemExit('the manifest in cores/%s names another core: %s' % (arguments.core, manifest.get('id')))
    origin = manifest['origin']
    mirror = manifest.get('mirror')
    if arguments.trial:
        origin, mirror = trial_sources(arguments.trial, arguments.original, origin, mirror)
    built_from = mirror or origin
    build = manifest['build']
    alone = build.get('kind') == 'standalone'
    patches = manifest.get('patches') or []
    lock = Lock(os.path.join(REPO, 'cores', arguments.core, 'lock.json'), arguments.record, trial=bool(arguments.trial))
    started = time.time()

    # ---- 0. the tools -------------------------------------------------------
    terminal = dict(os.environ)
    if build.get('tools'):
        tools = os.path.join(arguments.work, 'tools')
        for tool, archive_hash in toolchain.install(build['tools'], tools, os.path.join(arguments.work, 'dl', 'tools')).items():
            lock.check('tool:%s' % tool, archive_hash, 'SHA-256 of the archive of %s' % tool)
        terminal = toolchain.environment_of(build['tools'], tools, terminal)
    compiler = run(['emcc', '--version'], env=terminal).splitlines()[0]
    lock.check('toolchain', compiler, 'toolchain')

    # ---- 1. the source ------------------------------------------------------
    cache = os.path.join(arguments.work, 'dl')
    commit = built_from['commit']
    if arguments.trial:
        distance = {'ahead_by': mirror['changes'], 'behind_by': 0}
        archive = archive_of_tree(arguments.trial, commit, cache)
    else:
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
    libraries = build.get('libraries')
    library_archives = []
    for address in libraries['archives'] if libraries else []:
        library_archive = downloads.fetch_file(address, os.path.join(cache, 'libraries'))
        lock.check('library:%s' % downloads.name_in(address), sha256_of(library_archive),
                   'SHA-256 of %s' % downloads.name_in(address))
        library_archives.append(library_archive)

    # ---- 2. the tree, with our patches --------------------------------------
    os.makedirs(os.path.join(arguments.work, 'build'), exist_ok=True)
    tree = tempfile.mkdtemp(prefix='%s-%s-' % (arguments.core, commit[:7]), dir=os.path.join(arguments.work, 'build'))
    unpack(archive, tree)
    for path, sub_archive in submodule_archives:
        unpack(sub_archive, os.path.join(tree, path))
    licences = licence_files(manifest.get('license'), tree)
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
    compile_environment = dict(terminal, SOURCE_DATE_EPOCH=str(source_time))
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
    # Each compile is followed by a run that lists the files it read, which is
    # no part of it. What each was asked and answered goes to a folder.
    lists = os.path.join(tree, '_rl_files_read')
    os.makedirs(lists)
    listing = dict(compile_environment, EM_COMPILER_WRAPPER=os.path.join(HERE, 'files_read.py'), RL_FILES_READ=lists)
    # The link writes down the JavaScript it is given, for this build to be
    # held to what the manifest names.
    linked = os.path.join(tree, '_rl_javascript')
    os.makedirs(linked)
    # Emscripten ships some libraries as ports, which the first build that
    # names one fetches and builds into the compiler's cache. A core whose own
    # sources include a port's headers when they compile names the port in its
    # manifest, and a fresh toolchain builds it first: otherwise the build
    # would work only where an earlier build had left the port in the cache.
    for port in build.get('ports') or []:
        run(['embuilder', 'build', port], env=terminal)
    compile_started = time.time()
    if libraries:
        standalone.build_libraries(libraries, library_archives, tree, compile_environment, run)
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
        run(command, cwd=directory, env=listing)
        library = os.path.join(directory, build['library'])
    elif system == 'cmake':
        # Out of the source tree, so the project's files stay as unpacked.
        objects = os.path.join(tree, '_rl_build')
        run(['emcmake', 'cmake', '-S', directory, '-B', objects, '-DCMAKE_BUILD_TYPE=Release']
            + [argument.replace('{tree}', os.path.realpath(tree)) for argument in build.get('arguments') or []],
            env=compile_environment)
        said = run(['cmake', '--build', objects, '--target', build['target'], '--parallel', str(arguments.jobs)],
                   env=javascript.watched(listing, linked) if alone else listing)
        library = None if alone else os.path.join(objects, build['library'])
    else:
        raise SystemExit('the manifest names a build system this script does not know: %s' % system)
    compile_seconds = time.time() - compile_started
    if library and not os.path.exists(library):
        raise SystemExit('the build left no %s' % build['library'])
    compiles = compiles_of(lists, tree)
    read = set().union(*(files or () for _, files in compiles))
    if alone:
        read |= standalone.inputs_of(objects, build['target'], tree, terminal, run)
        read |= {entry['from'][len('{tree}/'):] for entry in build['files'] if entry['from'].startswith('{tree}/')}
    compiled = sorted(read)
    silent = sum(1 for _, files in compiles if files is None)
    if not compiled:
        raise SystemExit('no compile said which files of the source it read')
    if silent:
        print('%d of %d compiles did not say which files they read' % (silent, len(compiles)))
    options = compile_options(compiles, tree)
    lock.check('compile_options', options, 'set of compiler options', apart=options_apart)

    # ---- 4. the module ------------------------------------------------------
    if alone:
        host, host_identity = None, []
    else:
        # The last commit that changed the host: a change elsewhere in that
        # repository does not make another build.
        host = {
            'commit': run(['git', 'log', '-1', '--format=%H', '--', 'host'], cwd=arguments.host).strip(),
            'uncommitted_changes': bool(run(['git', 'status', '--porcelain', 'host'], cwd=arguments.host).strip()),
            'libretro_h_sha256': sha256_of(os.path.join(arguments.host, 'host', 'include', 'libretro.h')),
        }
        host_identity = [host['commit'], host['libretro_h_sha256']]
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
    if alone:
        built_with += ['standalone', build.get('tools'), libraries, build['files'], build['package']]
    identity = hashlib.sha256(json.dumps(
        [commit, [entry['sha256'] for entry in applied]] + host_identity + [compiler] + built_with
    ).encode()).hexdigest()[:10]
    build_id = '%s-%s-%s' % (commit[:7], 'try' if arguments.trial else 'p%d' % len(applied), identity)
    out = os.path.join(arguments.work, 'out', arguments.core, build_id)
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(out)
    if alone:
        # Its own CMake files linked it: the files that are the build are copied out.
        names = standalone.copy_files(build['files'], tree, objects, out)
        module, wasm = (os.path.join(out, next(name for name in names if name.endswith(ending))) for ending in ('.js', '.wasm'))
        # The first script is the module's own; another is one the app or the module starts.
        scripts = [standalone.source_of(entry['from'], tree, objects)
                   for entry in build['files'] if entry['from'].endswith(('.js', '.mjs'))]
        given, beside = javascript.given_to(scripts[0], linked), scripts[1:]
    else:
        module = os.path.join(out, '%s_rl.mjs' % arguments.core)
        link_environment = dict(terminal, RL_HOST_DIR=os.path.join(arguments.host, 'host'))
        link_environment.pop('EMCC_CFLAGS', None)
        link_options = [option.replace('{tree}', os.path.realpath(tree)) for option in build.get('link') or []]
        run([os.path.join(HERE, 'link_module.sh'), library, module] + (['--gpu'] if build.get('gpu') else [])
            + link_options + system_file_arguments(system_files, tree), env=javascript.watched(link_environment, linked))
        wasm = module[:-4] + '.wasm'
        given, beside = javascript.given_to(module, linked), ()

    # ---- 5. what the module imports, and the JavaScript it brings -----------
    imports = imports_of(wasm, module)
    lock.check('imports', imports, 'list of what the module imports', apart=names_apart)
    pieces, unread, gone = javascript.read_already(
        javascript.pieces_of(given, tree, None if alone else os.path.join(arguments.host, 'host'), beside, imports),
        manifest.get('javascript') or [])
    if (unread or gone) and not arguments.trial:
        raise SystemExit(javascript.words_of(unread, gone))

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
    elif alone:
        with open(module, encoding='utf-8') as handle:
            missing = standalone.missing_exports(handle.read(), build['exports'])
        checks.append({'name': 'exports', 'passed': not missing, 'lines': missing or ['%d functions, all there' % len(build['exports'])]})
        traps = standalone.traps_of(said)
        checks.append({'name': 'link', 'passed': not traps, 'lines': traps[:20] or ['no call turned into a trap']})
    else:
        checks.append({'name': 'none', 'passed': None, 'lines': ['the manifest names no game free to run: only the build was checked']})

    # ---- 7. the artifact ----------------------------------------------------
    if alone:
        package = os.path.join(out, build['package'])
        packed = standalone.write_package(out, names, {
            'core': arguments.core, 'build': build_id,
            'source': 'https://github.com/%s' % built_from['repository'], 'commit': commit,
            'original': 'https://github.com/%s' % origin['repository'], 'original_commit': origin['commit'],
            'compiler': compiler, 'license': manifest['license'].get('spdx'),
        }, build['package'], source_time, run)
    for path in licences:
        os.makedirs(os.path.join(out, 'licence', os.path.dirname(path)), exist_ok=True)
        shutil.copyfile(os.path.join(tree, path), os.path.join(out, 'licence', path))
    os.makedirs(os.path.join(out, 'source'))
    for source in sources + library_archives + ports_sources(build.get('ports') or [], terminal):
        shutil.copy2(source, os.path.join(out, 'source', os.path.basename(source)))
    for entry in applied:
        shutil.copy2(os.path.join(REPO, entry['file']), os.path.join(out, 'source', os.path.basename(entry['file'])))
    with open(os.path.join(out, 'compiled.json'), 'w', encoding='utf-8') as handle:
        json.dump(compiled, handle, indent=0)
        handle.write('\n')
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
        'host': host,
        'toolchain': compiler,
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
        **({'package': dict(file=build['package'], holds=packed, bytes=os.path.getsize(package), sha256=sha256_of(package)),
            'tools': build['tools']} if alone else {}),
        'imports': imports,
        'javascript': pieces,
        'license': dict(manifest['license'], files=[
            {'file': path, 'sha256': sha256_of(os.path.join(out, 'licence', path))} for path in licences]),
        'files_compiled': len(compiled),
        'compile_options': options,
        **({'trial': {'lock_differences': lock.differences,
                      'options_apart': options_apart(lock.expected.get('compile_options') or {}, options),
                      'javascript_unread': unread, 'javascript_gone': gone}}
           if arguments.trial else {}),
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
