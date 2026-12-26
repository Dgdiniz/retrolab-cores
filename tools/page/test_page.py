#!/usr/bin/env python3
"""Tests of the public page of the cores (make_page.py): that it says what was
written down and no more, and that the page here is of the manifests here.

usage: python3 tools/page/test_page.py
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_page  # noqa: E402
from make_page import originals  # noqa: E402  (make_page puts its folder on the path)

PASSED = dict.fromkeys(('starts', 'picture', 'sound', 'twice', 'state', 'follows', 'unseen', 'rollback'), True)
THEIRS, OURS = 'a' * 40, 'b' * 40


def manifest(core='tiny', **more):
    return dict({'id': core, 'systems': ['nes'], 'license': {'spdx': 'GPL-2.0-only AND MIT', 'files': ['COPYING', 'doc/mit.txt']},
                 'origin': {'repository': 'them/tiny', 'commit': THEIRS},
                 'mirror': {'repository': 'us/tiny-fork', 'commit': OURS, 'changes': 3}}, **more)


def core(own=(), games=(), seal=None, report=None, **more):
    return {'manifest': manifest(**more), 'own': list(own), 'games': list(games), 'seal': seal,
            'report': dict({'host': {'commit': 'c'}, 'checks': []}, **(report or {}))}


def seal(*environments, **more):
    return dict({'id': 'tiny', 'sha256': 'module', 'wasmSha256': 'wasm', 'netplay': 'rollback', 'environments': list(environments)}, **more)


class Words(unittest.TestCase):
    def test_a_licence_is_told_by_its_name_or_by_what_it_asks(self):
        said = make_page.licence_words
        self.assertEqual(said('MIT'), 'MIT')
        self.assertEqual(said('GPL-2.0-only AND (MIT OR Zlib)'), 'GPL-2.0-only, MIT or Zlib')
        self.assertEqual(said('LicenseRef-x-non-commercial'), 'its own terms, which allow no commercial use')
        self.assertEqual(said('MIT AND LicenseRef-x'), 'MIT, and parts under other terms')
        self.assertEqual(said('MIT AND LicenseRef-x AND LicenseRef-y-non-commercial'),
                         'MIT, and parts under other terms, some of which allow no commercial use')

    def test_the_places_of_a_seal_are_told_together(self):
        places = make_page.places_of
        self.assertEqual(places(seal('firefox-linux', 'chrome-windows', 'chrome-linux', 'firefox-windows')),
                         'Chrome and Firefox, on Windows and Linux')
        self.assertEqual(places(seal('chrome-linux', 'safari-ios', 'safari-mac')), 'Safari, on macOS and iOS; Chrome, on Linux')

    def test_a_browser_with_no_word_here_stops_the_page(self):
        with self.assertRaisesRegex(SystemExit, 'opera-linux'):
            make_page.places_of(seal('chrome-linux', 'opera-linux'))

    def test_a_cell_says_yes_only_when_every_program_did(self):
        def cell(*answers):
            return make_page.answered(('state', 'follows'), [dict(PASSED, follows=answer) for answer in answers])
        self.assertEqual([cell(True, True), cell(False), cell(True, False, True), cell(None), cell(True, None), cell()],
                         ['yes', 'no', 'in 2 of 3', '', 'yes', ''])


class Page(unittest.TestCase):
    def rows(self, text, name):
        return [line for line in text.splitlines() if line.startswith('| [%s](' % name) or line.startswith('| %s |' % name)]

    def test_a_core_is_told_with_where_it_comes_from_and_what_it_passed(self):
        text = make_page.page([core(own=[dict(PASSED, frames=600)], games=[dict(PASSED, frames=1200, frames_online=1500, rollback=False)],
                                    seal=seal('chrome-linux'))])
        is_, passed = self.rows(text, 'tiny')
        self.assertEqual(is_, '| [tiny](cores/tiny/manifest.yaml) | NES | [tiny](https://github.com/them/tiny) '
                         '| [aaaaaaa](https://github.com/them/tiny/commit/%s) | [3](https://github.com/us/tiny-fork/compare/%s...%s) '
                         '| [bbbbbbb](https://github.com/us/tiny-fork/commit/%s) '
                         '| GPL-2.0-only, MIT ([COPYING](https://github.com/us/tiny-fork/blob/%s/COPYING), '
                         '[doc/mit.txt](https://github.com/us/tiny-fork/blob/%s/doc/mit.txt)) |' % (THEIRS, THEIRS, OURS, OURS, OURS, OURS))
        self.assertEqual(passed, '| tiny | yes | yes | yes | yes | yes | in 1 of 2 | Chrome, on Linux | a program free to run and 1 game |')
        self.assertIn('Each run is of 600 to 1500 frames, which at 60 a second is 10 to 25 seconds', text)
        self.assertNotIn('No test here has run a game on these', text)

    def test_a_core_built_from_the_original_itself_has_no_change_of_ours(self):
        plain = core(own=[dict(PASSED, frames=600)])
        del plain['manifest']['mirror']
        self.assertIn('| none | [aaaaaaa](https://github.com/them/tiny/commit/%s) |' % THEIRS, self.rows(make_page.page([plain]), 'tiny')[0])

    def test_a_core_nobody_tried_is_said_with_why(self):
        alone = {'host': None, 'gpu': True, 'checks': [{'name': 'exports', 'passed': True}, {'name': 'link', 'passed': False}]}
        text = make_page.page([core(own=[dict(PASSED, frames=600)]), core(core='card', report={'gpu': True}), core(core='game'),
                               core(core='alone', report=alone)])
        self.assertIn('- card: the core draws with the graphics card', text)
        self.assertIn('- game: the tests had no game they could open on it.', text)
        self.assertIn('- alone: it is no libretro core, and the tests run nothing else. Its build was checked: '
                      'it gives the page every function the app calls.', text)
        self.assertEqual([len(self.rows(text, name)) for name in ('tiny', 'card', 'game', 'alone')], [2, 1, 1, 1])

    def test_the_cores_that_bring_javascript_are_named(self):
        one = core(own=[dict(PASSED, frames=600)], javascript=[{'name': 'x', 'sha256': 'y', 'for': 'z'}])
        self.assertIn(' tiny brings some, and the manifest says', make_page.page([one]))
        self.assertNotIn('brings some', make_page.page([core(own=[dict(PASSED, frames=600)])]))


class Found(unittest.TestCase):
    """What the builds, the tests and the app wrote down, read from their files."""

    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.work = held.name
        self.folder = os.path.join(self.work, 'out', 'tiny', OURS[:7] + '-p0-one')
        os.makedirs(self.folder)
        os.makedirs(os.path.join(self.work, 'update', 'checked'))
        self.write(os.path.join(self.folder, 'report.json'), {
            'id': 'tiny', 'origin': {'commit': THEIRS}, 'mirror': {'commit': OURS}, 'host': {'commit': 'c'}, 'checks': [],
            'module': {'file': 'tiny.mjs', 'sha256': 'module'}, 'wasm': {'sha256': 'wasm'}})
        patch = mock.patch.object(originals, 'manifests', lambda: [manifest()])
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, path, data):
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(data, handle)

    def read(self, seals=()):
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            found, = make_page.cores_here(list(seals), {}, self.work)
        return found, printed.getvalue()

    def test_a_seal_and_a_record_are_taken_only_for_the_build_they_name(self):
        path = os.path.join(self.work, 'update', 'checked', 'tiny.json')
        self.write(path, {'module': 'module', 'wasm': 'wasm', 'games': [dict(PASSED, frames=600)]})
        found, said = self.read([seal('chrome-linux')])
        self.assertEqual((len(found['games']), found['seal']['environments'], said), (1, ['chrome-linux'], ''))
        self.write(path, {'module': 'another', 'wasm': 'wasm', 'games': [dict(PASSED, frames=600)]})
        found, said = self.read([seal('chrome-linux', wasmSha256='another')])
        self.assertEqual((found['games'], found['seal']), ([], None))
        self.assertIn('a seal of tiny is of another build', said)

    def test_a_core_whose_build_is_not_here_stops_the_page(self):
        os.remove(os.path.join(self.folder, 'report.json'))
        with self.assertRaisesRegex(SystemExit, 'tiny: its build in use is not in'):
            self.read()


class Here(unittest.TestCase):
    def test_every_system_of_a_manifest_has_a_name(self):
        for one in originals.manifests():
            with self.subTest(one['id']):
                self.assertFalse([system for system in one['systems'] if system not in make_page.SYSTEMS])

    def test_the_page_is_of_the_commits_the_manifests_name(self):
        with open(os.path.join(originals.REPO, 'CORES.md'), encoding='utf-8') as handle:
            text = handle.read()
        for one in originals.manifests():
            with self.subTest(one['id']):
                self.assertIn(make_page.row(make_page.what_it_is({'manifest': one})), text,
                              'make the page again: tools/update/README.md, step 6')


if __name__ == '__main__':
    unittest.main(verbosity=1)
