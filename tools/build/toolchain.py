#!/usr/bin/env python3
"""The tools a core is built with, when its manifest names its own.

Most cores are built with the Emscripten tools on the path, at the version
their locks record. A project that is only known to build with other versions
names them in its manifest (build: tools:): the commit of emsdk, the version
of Emscripten it installs, and those of CMake and Ninja, taken from the
archives their projects publish for Linux on x86-64. build_core.py then uses
those whatever the path holds, so one round of the weekly update can build
every core from the same terminal.

They are installed once, by the first build that names them, each version in a
folder of its own under <work>/tools. An installation that stopped halfway is
taken up again by the next build.
"""
import os
import subprocess
import sys
import tarfile
import zipfile

import downloads

EMSDK = 'https://github.com/emscripten-core/emsdk.git'
CMAKE = 'https://github.com/Kitware/CMake/releases/download/v{0}/cmake-{0}-linux-x86_64.tar.gz'
NINJA = 'https://github.com/ninja-build/ninja/releases/download/v{0}/ninja-linux.zip'

# What a terminal set up for another Emscripten leaves behind, which would
# send this one to the other's settings or cache.
LEFT_BY_OTHERS = ('EM_CONFIG', 'EM_CACHE', 'EMSDK_NODE', 'EMSDK_PYTHON', 'EMCC_CFLAGS')


def folders_of(tools, folder):
    """Where the tools of these versions are, or will be: emsdk's folder, CMake's and Ninja's."""
    return (os.path.join(folder, 'emsdk-%s' % tools['emscripten']),
            os.path.join(folder, 'cmake-%s' % tools['cmake']),
            os.path.join(folder, 'ninja-%s' % tools['ninja']))


def environment_of(tools, folder, base):
    """A terminal's environment with these tools first on the path."""
    emsdk, cmake, ninja = folders_of(tools, folder)
    environment = {name: value for name, value in base.items() if name not in LEFT_BY_OTHERS}
    environment['EMSDK'] = emsdk
    environment['PATH'] = os.pathsep.join([os.path.join(emsdk, 'upstream', 'emscripten'),
                                           os.path.join(cmake, 'bin'), ninja, base.get('PATH', '')])
    return environment


def once(folder, install):
    """Run an installation that has not finished in this folder yet, and give
    what it said as it finished. Every step of one may be run again over what
    an earlier run left."""
    done = os.path.join(folder, '.installed')
    if not os.path.exists(done):
        print('installing %s' % folder, file=sys.stderr)
        os.makedirs(folder, exist_ok=True)
        said = install()
        with open(done, 'w', encoding='utf-8') as handle:
            handle.write('%s\n' % said)
    with open(done, encoding='utf-8') as handle:
        return handle.read().strip()


def step(command, folder, environment):
    result = subprocess.run(command, cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=environment)
    if result.returncode != 0:
        sys.stderr.write(result.stdout[-4000:])
        raise SystemExit('failed: %s' % ' '.join(command))


def unpack_cmake(archive, folder):
    """CMake's archive holds one folder, whose name is the archive's; what is in it goes in ours."""
    with tarfile.open(archive) as packed:
        members = []
        for member in packed.getmembers():
            _, _, member.name = member.name.partition('/')
            if member.name:
                members.append(member)
        packed.extractall(folder, members=members, filter='data')


def unpack_ninja(archive, folder):
    """Ninja's holds the program alone. Python unpacks a zip without its permissions, so the one to run it is set here."""
    with zipfile.ZipFile(archive) as packed:
        packed.extract('ninja', folder)
    os.chmod(os.path.join(folder, 'ninja'), 0o755)


def install(tools, folder, cache):
    """Bring the tools a manifest names to this computer, unless they are here. Gives the hashes of the
    archives CMake and Ninja came in; emsdk is a commit, which is a hash of what it holds."""
    emsdk, cmake, ninja = folders_of(tools, folder)
    clean = {name: value for name, value in os.environ.items() if name not in LEFT_BY_OTHERS}

    def bring_emsdk():
        step(['git', 'init', '--quiet'], emsdk, clean)
        step(['git', 'fetch', '--quiet', '--depth', '1', EMSDK, tools['emsdk']], emsdk, clean)
        step(['git', 'checkout', '--quiet', '--force', '--detach', tools['emsdk']], emsdk, clean)
        step(['./emsdk', 'install', tools['emscripten']], emsdk, clean)
        step(['./emsdk', 'activate', tools['emscripten']], emsdk, clean)
        return tools['emsdk']

    def bring(address, kept_in, unpack, into):
        archive = downloads.fetch_file(address, kept_in)
        unpack(archive, into)
        return downloads.sha256_of(archive)

    os.makedirs(folder, exist_ok=True)
    once(emsdk, bring_emsdk)
    return {
        'cmake': once(cmake, lambda: bring(CMAKE.format(tools['cmake']), cache, unpack_cmake, cmake)),
        # Ninja names its archive the same for every version, so each is kept in a folder of its own.
        'ninja': once(ninja, lambda: bring(NINJA.format(tools['ninja']), os.path.join(cache, 'ninja-%s' % tools['ninja']),
                                           unpack_ninja, ninja)),
    }
