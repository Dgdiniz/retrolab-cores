#!/usr/bin/env python3
"""What building an emulator that is no libretro core asks for beyond the rest.

Such a project (kind: standalone in its manifest) links itself: its own CMake
files make the module, with the functions its page calls, and nothing of it
is linked with libretrolab's host. What differs from a core is here:

  - the libraries it is linked with, which its own script builds from
    archives the manifest lists;
  - the files that are the build, more than a module's two;
  - the functions the app that runs it calls, which the module has to export;
  - the package: those files, its licence and a note of what it was built
    from, in one 7z archive, whose bytes depend on nothing but theirs.
"""
import json
import os
import re
import shutil
import sys

# A project's script that builds its libraries downloads what it does not
# find. The manifest lists every archive, so that each is held to its hash and
# kept beside the build: in the place of the programs that download, the
# script finds these.
DOWNLOADERS = ('curl', 'wget')
NO_DOWNLOAD = '''#!/bin/sh
echo "the manifest does not list everything this script needs: $(basename "$0") $*" >&2
exit 1
'''


def build_libraries(libraries, archives, tree, environment, run):
    """Build the libraries with the project's own script, given the archives it would download."""
    downloads = os.path.join(tree, libraries['downloads'])
    os.makedirs(downloads)
    for archive in archives:
        shutil.copy2(archive, os.path.join(downloads, os.path.basename(archive)))
    closed = os.path.join(tree, '_rl_no_download')
    os.makedirs(closed)
    for program in DOWNLOADERS:
        path = os.path.join(closed, program)
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(NO_DOWNLOAD)
        os.chmod(path, 0o755)
    into = os.path.join(tree, libraries['into'])
    run(['bash', os.path.join(tree, libraries['script']), into], cwd=tree,
        env=dict(environment, PATH=closed + os.pathsep + environment['PATH']))
    return into


def inputs_of(objects, target, tree, environment, run):
    """The files of the source a target of a Ninja build is made of: its
    sources, and what the link takes in besides them (the files packed beside
    the module, the scripts joined to its own). Headers are not among them."""
    if not os.path.exists(os.path.join(objects, 'build.ninja')):
        return set()
    root = os.path.realpath(tree)
    built = os.path.realpath(objects) + os.sep
    found = set()
    for line in run(['ninja', '-C', objects, '-t', 'inputs', target], env=environment).splitlines():
        path = os.path.realpath(os.path.join(objects, line.strip()))
        if path.startswith(root + os.sep) and not path.startswith(built) and os.path.isfile(path):
            found.add(os.path.relpath(path, root))
    return found


def source_of(path, tree, objects):
    """Where a file of the build is: in the build's folder, or in the source when its path begins with {tree}."""
    return os.path.join(tree, path[len('{tree}/'):]) if path.startswith('{tree}/') else os.path.join(objects, path)


def copy_files(entries, tree, objects, out):
    """Copy the files that are the build to the artifact, each from the build's folder, or from the source
    when its path begins with {tree}. Returns their names, in the manifest's order."""
    names = []
    for entry in entries:
        path = entry['from']
        source = source_of(path, tree, objects)
        if not os.path.isfile(source):
            raise SystemExit('the build left no %s' % path)
        name = entry.get('to') or os.path.basename(path)
        if os.sep in name or name in names:
            raise SystemExit('two files of the build cannot both be %s' % name)
        shutil.copyfile(source, os.path.join(out, name))
        names.append(name)
    return names


def missing_exports(script, wanted):
    """The functions the app calls that a module's script does not give the page. Emscripten writes each as
    Module["_name"]=..., or Module._name=..., in the script."""
    return [name for name in wanted if not re.search(r'Module(\["%s"\]|\.%s)\s*=' % (re.escape(name), re.escape(name)), script)]


def traps_of(said):
    """The calls the linker turned into traps: it warns that the two sides of a call do not agree, and goes on."""
    return [line.strip() for line in said.splitlines() if 'signature mismatch' in line]


def write_package(folder, names, note, name, time, run):
    """The one file the app takes: the build's files and a note of what it was built from, in a 7z archive.
    The same files give the same archive: one thread, and one date and one set of permissions for all."""
    with open(os.path.join(folder, 'build.json'), 'w', encoding='utf-8') as handle:
        json.dump(note, handle, indent=2)
        handle.write('\n')
    names = names + ['build.json']
    for each in names:
        os.chmod(os.path.join(folder, each), 0o644)
        os.utime(os.path.join(folder, each), (time, time))
    run(['7z', 'a', '-t7z', '-mx=9', '-mmt=1', '-bso0', '-bsp0', name] + names, cwd=folder)
    return names


if __name__ == '__main__':
    sys.exit('this file holds what build_core.py calls for a manifest of kind standalone')
