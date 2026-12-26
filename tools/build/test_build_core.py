#!/usr/bin/env python3
"""Tests of what a build asks of a core's licence (build_core.py), and of what
the manifests here say of theirs.

usage: python3 tools/build/test_build_core.py

SPDX-License-Identifier: MIT
"""
import glob
import os
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_core  # noqa: E402


class Licence(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.tree = os.path.join(held.name, 'tree')
        for path, words in (('tree/COPYING', 'the words'), ('tree/part/licence.txt', 'its own'), ('tree/EMPTY', ''), ('OUTSIDE', 'x')):
            path = os.path.join(held.name, path)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(words)

    def files(self, *paths):
        return build_core.licence_files({'spdx': 'MIT', 'files': list(paths)}, self.tree)

    def test_the_files_the_manifest_names_are_the_ones_kept(self):
        self.assertEqual(self.files('COPYING', 'part/licence.txt'), ['COPYING', 'part/licence.txt'])

    def test_a_manifest_that_names_none_stops_the_build(self):
        for licence in (None, {'spdx': 'MIT'}, {'spdx': 'MIT', 'files': []}):
            with self.assertRaisesRegex(SystemExit, 'license: files:'):
                build_core.licence_files(licence, self.tree)

    def test_one_that_is_not_in_the_source_or_says_nothing_stops_the_build(self):
        for path in ('LICENSE', 'part', 'EMPTY', '../OUTSIDE'):
            with self.assertRaisesRegex(SystemExit, 'the source holds no %s' % path.replace('.', r'\.')):
                self.files('COPYING', path)


class Manifests(unittest.TestCase):
    def test_each_names_a_licence_and_the_files_that_hold_it(self):
        paths = glob.glob(os.path.join(build_core.REPO, 'cores', '*', 'manifest.yaml'))
        self.assertTrue(paths)
        for path in paths:
            with self.subTest(path), open(path, encoding='utf-8') as handle:
                licence = yaml.safe_load(handle)['license']
                self.assertTrue(licence['spdx'] and licence['files'])
                self.assertFalse([file for file in licence['files'] if not isinstance(file, str) or os.path.isabs(file)])


if __name__ == '__main__':
    unittest.main(verbosity=1)
