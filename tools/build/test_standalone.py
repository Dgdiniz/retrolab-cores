#!/usr/bin/env python3
"""Tests of what an emulator that is no libretro core is built with:
standalone.py, toolchain.py and downloads.py. They need no Emscripten and no
network: small files stand in for what a build finds.

usage: python3 tools/build/test_standalone.py

SPDX-License-Identifier: MIT
"""
import hashlib
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import downloads  # noqa: E402
import standalone  # noqa: E402
import toolchain  # noqa: E402


def run(command, **options):
    result = subprocess.run(command, capture_output=True, text=True, **options)
    if result.returncode != 0:
        raise SystemExit('failed: %s\n%s' % (' '.join(command), result.stdout + result.stderr))
    return result.stdout


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def write(self, name, words, mode=0o644):
        path = os.path.join(self.folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as handle:
            handle.write(words if isinstance(words, bytes) else words.encode())
        os.chmod(path, mode)
        return path


class Files(Folder):
    def test_each_comes_from_the_build_or_from_the_source_and_keeps_the_manifests_order(self):
        self.write('objects/bin/a.wasm', 'module')
        self.write('tree/web/worker.js', 'worker')
        self.write('tree/COPYING', 'licence')
        os.makedirs(os.path.join(self.folder, 'out'))
        names = standalone.copy_files(
            [{'from': 'bin/a.wasm'}, {'from': '{tree}/web/worker.js'}, {'from': '{tree}/COPYING', 'to': 'license.txt'}],
            os.path.join(self.folder, 'tree'), os.path.join(self.folder, 'objects'), os.path.join(self.folder, 'out'))
        self.assertEqual(names, ['a.wasm', 'worker.js', 'license.txt'])
        with open(os.path.join(self.folder, 'out', 'license.txt'), encoding='utf-8') as handle:
            self.assertEqual(handle.read(), 'licence')

    def test_one_the_build_did_not_leave_stops_it_and_so_do_two_of_one_name(self):
        self.write('objects/a.js', 'a')
        self.write('objects/other/a.js', 'b')
        os.makedirs(os.path.join(self.folder, 'out'))
        places = [os.path.join(self.folder, name) for name in ('tree', 'objects', 'out')]
        with self.assertRaisesRegex(SystemExit, 'left no bin/b.js'):
            standalone.copy_files([{'from': 'bin/b.js'}], *places)
        with self.assertRaisesRegex(SystemExit, 'cannot both be a.js'):
            standalone.copy_files([{'from': 'a.js'}, {'from': 'other/a.js'}], *places)


class Module(unittest.TestCase):
    def test_a_function_the_app_calls_is_found_however_the_script_gives_it(self):
        script = 'var _a=Module["_a"]=wasmExports["a"];Module._b = b;Module["_ccc"]=c'
        self.assertEqual(standalone.missing_exports(script, ['_a', '_b', '_c', '_ccc']), ['_c'])

    def test_a_call_turned_into_a_trap_is_said_and_another_warning_is_not(self):
        said = 'wasm-ld: warning: function signature mismatch: f\n>>> defined as () -> void\nwarning: unused\n'
        self.assertEqual(standalone.traps_of(said), ['wasm-ld: warning: function signature mismatch: f'])


class Libraries(Folder):
    def build(self, script, archives):
        self.write('tree/deps.sh', script)
        return standalone.build_libraries({'script': 'deps.sh', 'downloads': 'fetched', 'into': 'libs'}, archives,
                                          os.path.join(self.folder, 'tree'), dict(os.environ), run)

    def test_the_projects_script_finds_the_archives_and_is_told_where_to_leave_the_libraries(self):
        archive = self.write('cache/zlib.tar.gz', 'zlib')
        into = self.build('[ -f fetched/zlib.tar.gz ] || curl https://example.org/zlib.tar.gz\nmkdir "$1" && cp fetched/* "$1"\n', [archive])
        self.assertEqual(os.listdir(into), ['zlib.tar.gz'])

    def test_a_script_that_would_download_what_no_manifest_lists_stops_the_build(self):
        for program in standalone.DOWNLOADERS:
            with self.assertRaisesRegex(SystemExit, 'does not list everything this script needs: %s https' % program):
                self.build('set -e\n%s https://example.org/new.tar.gz\n' % program, [])
            shutil.rmtree(os.path.join(self.folder, 'tree'))


class Inputs(Folder):
    # Ninja says what a target is made of, one path a line, from the build's folder.
    NINJA = '#!/bin/sh\n[ "$*" = "-C %s -t inputs app" ] || exit 1\nprintf "%%s\\n" ../src/a.c lib/b.o ../src/a.c ../gone.c /usr/include/stdio.h\n'

    def test_the_sources_of_a_target_are_told_from_what_was_built_and_from_what_is_not_the_projects(self):
        tree = os.path.join(self.folder, 'tree')
        self.write('tree/src/a.c', '')
        self.write('tree/build/lib/b.o', '')
        self.write('tree/build/build.ninja', '')
        objects = os.path.join(tree, 'build')
        self.write('bin/ninja', self.NINJA % objects, 0o755)
        environment = dict(os.environ, PATH=os.path.join(self.folder, 'bin') + os.pathsep + os.environ['PATH'])
        self.assertEqual(standalone.inputs_of(objects, 'app', tree, environment, run), {'src/a.c'})

    def test_a_build_of_makefiles_has_none_to_give(self):
        self.assertEqual(standalone.inputs_of(self.folder, 'app', self.folder, {}, run), set())


@unittest.skipUnless(shutil.which('7z'), 'the package is made with 7z')
class Package(Folder):
    def package(self, place, mode):
        for name, words in (('b.wasm', 'module ' * 900), ('a.js', 'script')):
            os.utime(self.write('%s/%s' % (place, name), words, mode), (len(place), len(place)))
        names = standalone.write_package(os.path.join(self.folder, place), ['b.wasm', 'a.js'], {'core': 'x', 'commit': 'c' * 40},
                                         'x.data', 1000000000, run)
        self.assertEqual(names, ['b.wasm', 'a.js', 'build.json'])
        return pathlib.Path(self.folder, place, 'x.data').read_bytes()

    def test_the_same_files_give_the_same_bytes_wherever_and_whenever_they_were_written(self):
        first = self.package('one', 0o644)
        self.assertEqual(first, self.package('another place', 0o755))
        self.assertEqual(first[:2], b'7z')


class Tools(Folder):
    TOOLS = {'emsdk': 'e' * 40, 'emscripten': '6.0.12', 'cmake': '4.4.4', 'ninja': '1.13.2'}

    def test_a_terminal_gets_them_first_and_nothing_another_emscripten_left(self):
        environment = toolchain.environment_of(self.TOOLS, '/work/tools', {'PATH': '/usr/bin', 'EM_CONFIG': '/other', 'HOME': '/home'})
        self.assertEqual(environment, {
            'HOME': '/home', 'EMSDK': '/work/tools/emsdk-6.0.12',
            'PATH': '/work/tools/emsdk-6.0.12/upstream/emscripten:/work/tools/cmake-4.4.4/bin:/work/tools/ninja-1.13.2:/usr/bin'})

    def test_an_installation_runs_until_it_ends_and_then_no_more(self):
        calls = []

        def stops():
            calls.append('stops')
            raise SystemExit('no network')

        def ends():
            calls.append('ends')
            return 'its hash'
        place = os.path.join(self.folder, 'tool')
        with self.assertRaises(SystemExit):
            toolchain.once(place, stops)
        self.assertEqual([toolchain.once(place, ends), toolchain.once(place, ends)], ['its hash', 'its hash'])
        self.assertEqual(calls, ['stops', 'ends'])

    def test_what_cmake_and_ninja_come_in_is_opened_ready_to_run(self):
        packed = os.path.join(self.folder, 'cmake.tar.gz')
        with tarfile.open(packed, 'w:gz') as archive:
            for name, words in (('cmake-4.4.4-linux-x86_64/bin/cmake', b'cmake'), ('cmake-4.4.4-linux-x86_64/share/list', b'list')):
                member = tarfile.TarInfo(name)
                member.size, member.mode = len(words), 0o755
                archive.addfile(member, io.BytesIO(words))
        toolchain.unpack_cmake(packed, os.path.join(self.folder, 'cmake'))
        self.assertTrue(os.access(os.path.join(self.folder, 'cmake/bin/cmake'), os.X_OK))
        packed = os.path.join(self.folder, 'ninja.zip')
        with zipfile.ZipFile(packed, 'w') as archive:
            archive.writestr('ninja', 'ninja')
        toolchain.unpack_ninja(packed, os.path.join(self.folder, 'ninja'))
        self.assertTrue(os.access(os.path.join(self.folder, 'ninja/ninja'), os.X_OK))


class Downloads(Folder):
    def test_a_file_is_fetched_once_under_the_name_its_address_ends_in(self):
        served = self.write('served/z 1.tar.gz', 'zlib')
        address, cache = pathlib.Path(served).as_uri(), os.path.join(self.folder, 'cache')
        target = downloads.fetch_file(address, cache)
        os.remove(served)
        self.assertEqual(downloads.fetch_file(address, cache), target)
        self.assertEqual(os.listdir(cache), [downloads.name_in(address)])
        self.assertEqual(downloads.sha256_of(target), hashlib.sha256(b'zlib').hexdigest())

    def test_one_that_does_not_come_whole_leaves_nothing_a_later_build_would_take(self):
        self.write('bin/curl', '#!/bin/sh\nfor word in "$@"; do [ "$last" = --output ] && echo half > "$word"; last="$word"; done\nexit 18\n', 0o755)
        cache = os.path.join(self.folder, 'cache')
        with mock.patch.dict(os.environ, PATH=os.path.join(self.folder, 'bin') + os.pathsep + os.environ['PATH']):
            with self.assertRaisesRegex(SystemExit, 'could not fetch'):
                downloads.fetch_file('https://example.org/file.tar.gz', cache)
        self.assertEqual(os.listdir(cache), [])


if __name__ == '__main__':
    unittest.main()
