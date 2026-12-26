"""What the commands of the weekly update share.

The cores' manifests; for each core, a git repository on this computer with
the original's history and our commits; which of a source's files our build
of it is made of; and what was looked at in an earlier round.

The repositories are in <work>/update/git/, one for each original, with no
working tree. They hold every commit and every folder listing, and the bytes
of a file only once something asks for them, so the first round takes
seconds a core and the next ones less.
"""
import json
import os
import re
import subprocess
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, 'tools', 'build'))
from build_core import git_url_of  # noqa: E402

WORK = os.path.expanduser('~/cores/work')
LOOKED_AT = os.path.join(HERE, 'looked_at.json')

# Where a repository keeps the newest commit of the original's default
# branch, and the commit of the mirror our manifest names.
NEWEST = 'refs/update/newest'
OURS = 'refs/update/ours'

# What a changed file is, when no build of ours reads it.
LICENCE = re.compile(r'(^|/)(licen[cs]es?|copying|copyright)([._-][^/]*)?(/|$)', re.I)
RECIPE = re.compile(r'(^|/)((gnu)?makefile[^/]*|cmakelists\.txt|[^/]+\.(mk|mak|cmake))$', re.I)
SOURCE = re.compile(r'\.(c|cc|cpp|cxx|h|hh|hpp|hxx|inc|inl|ipp|s|asm)$', re.I)

# The kinds a change may be of. The first three can change the module we
# build; the rest cannot.
COMPILED = 'compiled'    # a source or a header our build reads
SUBMODULE = 'submodule'  # another project's source, moved to another commit
BUILT_BY = 'recipe'      # a makefile or a CMake file: how it is built
LICENSED = 'licence'
NOT_OURS = 'source'      # a source our build does not read
OTHER = 'other'
REACHING = (COMPILED, SUBMODULE, BUILT_BY)


def git(folder, *arguments, check=True, **options):
    """What git prints in a folder; an error stops with git's own words."""
    environment = dict(os.environ, GIT_TERMINAL_PROMPT='0')
    result = subprocess.run(['git', '-C', folder] + list(arguments), capture_output=True, text=True,
                            errors='replace', env=environment, **options)
    if check and result.returncode != 0:
        raise SystemExit('git %s failed in %s:\n%s' % (arguments[0], folder, result.stderr.strip()[-2000:]))
    return result.stdout if check else result


def manifests():
    """Every core's manifest, in the order of their ids."""
    found = []
    cores = os.path.join(REPO, 'cores')
    for core in sorted(os.listdir(cores)):
        path = os.path.join(cores, core, 'manifest.yaml')
        if os.path.exists(path):
            with open(path, encoding='utf-8') as handle:
                found.append(yaml.safe_load(handle))
    return found


def manifest_of(core):
    for manifest in manifests():
        if manifest['id'] == core:
            return manifest
    raise SystemExit('no core named %s under cores/' % core)


def commit_built(manifest):
    """The commit our build is made from: the mirror's, or the original's when the core has no mirror."""
    return (manifest.get('mirror') or manifest['origin'])['commit']


def newest_of(repository):
    """The original's default branch and the newest commit on it, in one
    request to its host. LookupError when the host does not answer it."""
    answer = subprocess.run(['git', 'ls-remote', '--symref', git_url_of(repository), 'HEAD'],
                            capture_output=True, text=True, timeout=120, env=dict(os.environ, GIT_TERMINAL_PROMPT='0'))
    branch = re.search(r'^ref: refs/heads/(\S+)\tHEAD$', answer.stdout, re.M)
    commit = re.search(r'^([0-9a-f]{40})\tHEAD$', answer.stdout, re.M)
    if answer.returncode != 0 or not branch or not commit:
        raise LookupError('its host does not answer: %s' % (answer.stderr.strip().splitlines() or ['no words'])[-1])
    return branch.group(1), commit.group(1)


def has_commit(store, commit):
    """Whether a commit is in a repository. Asked this way, git answers with
    what it has and does not go to the network for it."""
    return git(store, 'rev-list', '--missing=allow-any', '--max-count=1', commit, check=False).returncode == 0


def store_of(manifest, work=WORK):
    return os.path.join(work, 'update', 'git', manifest['origin']['repository'].replace('/', '__') + '.git')


def history_of(manifest, newest, work=WORK):
    """The core's repository on this computer, holding the original up to
    `newest` and the commit we build. Returns its folder."""
    store = store_of(manifest, work)
    if not os.path.exists(store):
        os.makedirs(os.path.dirname(store), exist_ok=True)
        half = store + '.half'
        if os.path.exists(half):
            raise SystemExit('a clone was left unfinished: remove %s and run again' % half)
        url = git_url_of(manifest['origin']['repository'])
        result = subprocess.run(['git', 'clone', '--quiet', '--bare', '--filter=blob:none', '--no-tags',
                                 '--single-branch', url, half], capture_output=True, text=True,
                                env=dict(os.environ, GIT_TERMINAL_PROMPT='0'))
        if result.returncode != 0:
            raise SystemExit('could not clone %s:\n%s' % (url, result.stderr.strip()[-2000:]))
        os.rename(half, store)
    if not has_commit(store, newest):
        git(store, 'fetch', '--quiet', '--no-tags', '--filter=blob:none', 'origin', newest)
    git(store, 'update-ref', NEWEST, newest)
    if not has_commit(store, manifest['origin']['commit']):
        git(store, 'fetch', '--quiet', '--no-tags', '--filter=blob:none', 'origin', manifest['origin']['commit'])
    mirror = manifest.get('mirror')
    if mirror:
        remote = mirror_remote(store, mirror)
        if not has_commit(store, mirror['commit']):
            git(store, 'fetch', '--quiet', '--no-tags', '--filter=blob:none', remote, mirror['commit'])
        git(store, 'update-ref', '%s/%s' % (OURS, manifest['id']), mirror['commit'])
    return store


def mirror_remote(store, mirror):
    """The remote of a repository that names our mirror. A file of a commit
    of ours is fetched from it when it is first asked for."""
    name = 'mirror'
    known = git(store, 'config', '--get', 'remote.%s.url' % name, check=False).stdout.strip()
    url = git_url_of(mirror['repository'])
    if known != url:
        if known:
            git(store, 'remote', 'remove', name)
        git(store, 'remote', 'add', name, url)
        git(store, 'config', 'remote.%s.promisor' % name, 'true')
        git(store, 'config', 'remote.%s.partialclonefilter' % name, 'blob:none')
    return name


def is_ancestor(store, older, newer):
    return git(store, 'merge-base', '--is-ancestor', older, newer, check=False).returncode == 0


def count_between(store, since, until):
    return int(git(store, 'rev-list', '--count', '%s..%s' % (since, until)))


def raw_changes(text):
    """The files of git's raw listing of a change: (path, letter, mode after)."""
    changes = []
    for line in text.splitlines():
        found = re.match(r'^:(\d+) (\d+) \S+ \S+ ([A-Z])\d*\t(.+)$', line)
        if found:
            before, after, letter, path = found.groups()
            changes.append((unquoted(path), letter, before if letter == 'D' else after))
    return changes


def unquoted(path):
    """git writes a path with a letter outside ASCII, or a quote, between quotes and with escapes."""
    if not (path.startswith('"') and path.endswith('"')):
        return path
    escapes = {'n': b'\n', 't': b'\t', '"': b'"', '\\': b'\\'}

    def byte(found):
        word = found.group(1)
        return (escapes[word] if word in escapes else bytes([int(word, 8)])).decode('latin-1')
    return re.sub(r'\\([0-7]{3}|.)', byte, path[1:-1]).encode('latin-1').decode('utf-8', 'replace')


def commits_between(store, since, until):
    """The original's commits after `since`, up to `until`, the oldest first:
    each one's hash, date, words, and the files it changed. A merge brings no
    files of its own here: they are in the commits it merges, and in the
    difference between the two ends."""
    text = git(store, 'log', '--reverse', '--topo-order', '--raw', '--no-renames', '--no-abbrev',
               '--format=%x00%H%x1f%cs%x1f%an%x1f%P%x1f%s', '%s..%s' % (since, until))
    commits = []
    for part in text.split('\0')[1:]:
        head, _, listing = part.partition('\n')
        commit, date, author, parents, subject = head.split('\x1f', 4)
        commits.append({'commit': commit, 'date': date, 'author': author, 'subject': subject,
                        'merge': len(parents.split()) > 1, 'files': raw_changes(listing)})
    return commits


def difference(store, since, until):
    """The files that differ between two commits."""
    return raw_changes(git(store, 'diff', '--raw', '--no-renames', '--no-abbrev', since, until))


def kind_of(path, mode, compiled):
    """What a changed file is to our build. `compiled` is the set of files
    the build reads, or None when no build here has written its list: a
    source then counts as one the build may read."""
    if mode == '160000':
        return SUBMODULE
    if compiled is not None and path in compiled:
        return COMPILED
    if RECIPE.search(path):
        return BUILT_BY
    if LICENCE.search(path):
        return LICENSED
    if SOURCE.search(path):
        return NOT_OURS if compiled is not None else COMPILED
    return OTHER


def by_kind(files, compiled):
    """The files of a change, grouped by what they are to our build."""
    groups = {}
    for path, letter, mode in files:
        groups.setdefault(kind_of(path, mode, compiled), []).append((path, letter))
    return groups


def reaches(files, compiled):
    """Whether a change can make our module another one."""
    return any(kind_of(path, mode, compiled) in REACHING for path, _, mode in files)


def builds_in_use(manifest, work=WORK):
    """The builds of the commit the manifest names that are kept in the work
    folder, the newest first. A trial is never one."""
    folder = os.path.join(work, 'out', manifest['id'])
    commit = commit_built(manifest)
    found = []
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        report_path = os.path.join(folder, name, 'report.json')
        if not name.startswith(commit[:7] + '-p') or not os.path.exists(report_path):
            continue
        with open(report_path, encoding='utf-8') as handle:
            report = json.load(handle)
        if (report.get('mirror') or report['origin'])['commit'] == commit:
            found.append((os.path.getmtime(report_path), os.path.join(folder, name)))
    return [path for _, path in sorted(found, reverse=True)]


def build_in_use(manifest, served=None, work=WORK):
    """Of those builds, the one the app says it runs; the newest when it says
    none, or one that is not here. None when there is no build."""
    builds = builds_in_use(manifest, work)
    return next((path for path in builds if os.path.basename(path) == served), builds[0] if builds else None)


def kept_here(name, work=WORK, path=None):
    """What a file of the weekly update says that is of whoever runs it, and in
    no repository: games.json, app.json. Nothing when there is no such file."""
    path = path or os.path.join(work, 'update', name)
    if not os.path.exists(path):
        return {}
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def compiled_in(folder):
    """The files of the source a build read, from the list it wrote; None for a build with no list."""
    path = os.path.join(folder, 'compiled.json')
    if not os.path.exists(path):
        return None
    with open(path, encoding='utf-8') as handle:
        return set(json.load(handle))


def compiled_by(manifest, work=WORK):
    """The files of the source our build reads, from the newest build of this
    commit here that wrote their list; None when none did."""
    lists = (compiled_in(folder) for folder in builds_in_use(manifest, work))
    return next((names for names in lists if names is not None), None)


def counted(number, word):
    return '%d %s%s' % (number, word, '' if number == 1 else 's')


def looked_at():
    """What was looked at in earlier rounds: for a core, the original's
    commit seen last, the day, and what was decided about it."""
    if not os.path.exists(LOOKED_AT):
        return {}
    with open(LOOKED_AT, encoding='utf-8') as handle:
        return json.load(handle)


def write_looked_at(core, commit, day, words):
    entries = looked_at()
    entries[core] = {'commit': commit, 'day': day, 'words': words}
    with open(LOOKED_AT, 'w', encoding='utf-8') as handle:
        json.dump(dict(sorted(entries.items())), handle, indent=2, ensure_ascii=False)
        handle.write('\n')
