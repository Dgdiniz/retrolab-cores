#!/usr/bin/env python3
"""The weekly update's commands, tried on small repositories made here: an
original, a mirror of it with a commit of ours, and a factory with one core.

usage: python3 tools/update/test_update.py
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'build'))
import accept_update  # noqa: E402
import build_core  # noqa: E402
import originals  # noqa: E402
import try_update  # noqa: E402
import upstream_report  # noqa: E402

COMPILED = {'src/cpu.c', 'src/cpu.h'}


def git(folder, *arguments):
    return subprocess.run(['git', '-C', folder, '-c', 'user.name=T', '-c', 'user.email=t@example.com'] + list(arguments),
                          check=True, capture_output=True, text=True).stdout.strip()


def commit(folder, words, **files):
    """A commit of these files (a double underscore stands for a slash, a trailing _c for .c)."""
    for name, text in files.items():
        path = os.path.join(folder, name.replace('__', '/').replace('_c', '.c').replace('_h', '.h').replace('_txt', '.txt'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(text)
    git(folder, 'add', '-A')
    git(folder, 'commit', '-q', '-m', words)
    return git(folder, 'rev-parse', 'HEAD')


class Kinds(unittest.TestCase):
    def test_a_change_is_told_by_what_our_build_does_with_it(self):
        kind = originals.kind_of
        self.assertEqual(kind('src/cpu.c', '100644', COMPILED), originals.COMPILED)
        self.assertEqual(kind('src/other.c', '100644', COMPILED), originals.NOT_OURS)
        self.assertEqual(kind('src/other.c', '100644', None), originals.COMPILED)
        self.assertEqual(kind('Makefile.common', '100644', COMPILED), originals.BUILT_BY)
        self.assertEqual(kind('src/CMakeLists.txt', '100644', COMPILED), originals.BUILT_BY)
        self.assertEqual(kind('third/zlib', '160000', COMPILED), originals.SUBMODULE)
        self.assertEqual(kind('LICENSE.txt', '100644', COMPILED), originals.LICENSED)
        self.assertEqual(kind('licenses/mit.txt', '100644', COMPILED), originals.LICENSED)
        self.assertEqual(kind('docs/relicensed.md', '100644', COMPILED), originals.OTHER)
        self.assertEqual(kind('intl/pt_br.json', '100644', COMPILED), originals.OTHER)

    def test_only_what_we_compile_carry_or_build_by_can_change_the_module(self):
        def file(path, mode='100644'):
            return (path, 'M', mode)
        self.assertTrue(originals.reaches([file('README.md'), file('src/cpu.h')], COMPILED))
        self.assertTrue(originals.reaches([file('Makefile')], COMPILED))
        self.assertFalse(originals.reaches([file('README.md'), file('LICENSE'), file('src/other.c')], COMPILED))

    def test_a_name_git_writes_with_escapes_is_read_back(self):
        self.assertEqual(originals.unquoted('"doc/portugu\\303\\252s \\"a\\".md"'), 'doc/português "a".md')
        self.assertEqual(originals.unquoted('src/cpu.c'), 'src/cpu.c')


class OnRepositories(unittest.TestCase):
    """The original gets commits after the mirror was made."""

    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.work = os.path.join(held.name, 'work')
        self.original = os.path.join(held.name, 'original')
        self.mirror = os.path.join(held.name, 'mirror')
        os.makedirs(self.original)
        git(self.original, 'init', '-q', '-b', 'main')
        # A host lets a fetch leave the files' bytes for later, and name any commit.
        git(self.original, 'config', 'uploadpack.allowFilter', 'true')
        git(self.original, 'config', 'uploadpack.allowAnySHA1InWant', 'true')
        self.base = commit(self.original, 'first', src__cpu_c='one\ntwo\nthree\nfour\nfive\n', src__other_c='x\n')
        subprocess.run(['git', 'clone', '-q', self.original, self.mirror], check=True, capture_output=True)
        git(self.mirror, 'config', 'uploadpack.allowFilter', 'true')
        git(self.mirror, 'config', 'uploadpack.allowAnySHA1InWant', 'true')
        git(self.mirror, 'checkout', '-q', '-b', 'retrolab')
        self.ours = commit(self.mirror, 'ours: a line at the end', src__cpu_c='one\ntwo\nthree\nfour\nfive\nours\n')
        self.manifest = {
            'id': 'tiny',
            'origin': {'repository': 'them/tiny', 'commit': self.base},
            'mirror': {'repository': 'us/tiny', 'branch': 'retrolab', 'commit': self.ours, 'changes': 1},
        }
        addresses = {'them/tiny': 'file://' + self.original, 'us/tiny': 'file://' + self.mirror}
        patch = mock.patch.object(originals, 'git_url_of', addresses.__getitem__)
        patch.start()
        self.addCleanup(patch.stop)

    def move(self, newest, going_on=False, again=False):
        store = originals.history_of(self.manifest, newest, self.work)
        tree = os.path.join(self.work, 'update', 'tiny', 'source')
        os.makedirs(os.path.dirname(tree), exist_ok=True)
        try_update.moved_tree(self.manifest, store, newest, tree, going_on, again)
        return store, tree

    def test_the_newest_commit_is_asked_of_the_host(self):
        self.assertEqual(originals.newest_of('them/tiny'), ('main', self.base))
        with mock.patch.object(originals, 'git_url_of', lambda name: 'file:///nowhere/at/all'):
            with self.assertRaises(LookupError):
                originals.newest_of('them/tiny')

    def test_the_report_counts_what_reaches_our_build(self):
        commit(self.original, 'a word in the readme', README_txt='hi\n')
        commit(self.original, 'another file', src__other_c='y\n')
        newest = commit(self.original, 'the processor', src__cpu_c='ONE\ntwo\nthree\nfour\nfive\n')
        folder = os.path.join(self.work, 'out', 'tiny', self.ours[:7] + '-p0-abc')
        os.makedirs(folder)
        for name, data in (('report.json', {'origin': {'commit': self.base}, 'mirror': {'commit': self.ours}}),
                           ('compiled.json', sorted(COMPILED))):
            with open(os.path.join(folder, name), 'w', encoding='utf-8') as handle:
                json.dump(data, handle)
        entry = upstream_report.report_core(self.manifest, ('main', newest), {}, self.work)
        self.assertEqual((entry['ahead_by'], len(entry['reaching']), entry['files_that_differ']), (3, 1, 1))
        self.assertTrue(entry['on_branch'] and entry['knows_files'])
        # Looked at up to the second: one commit came after.
        second = git(self.original, 'rev-parse', 'HEAD~1')
        seen = {'tiny': {'commit': second, 'day': '2026-01-01', 'words': 'nothing for us'}}
        self.assertEqual(upstream_report.report_core(self.manifest, ('main', newest), seen, self.work)['since_look'], 1)
        # A trial of the same commit is never the build in use.
        self.assertEqual(originals.builds_in_use(self.manifest, self.work), [folder])

    def test_a_core_at_the_newest_commit_has_no_row(self):
        entry = upstream_report.report_core(self.manifest, ('main', self.base), {}, self.work)
        self.assertIsNone(upstream_report.row(entry))

    def test_our_commit_goes_on_top_of_the_newest_one(self):
        newest = commit(self.original, 'the processor', src__cpu_c='ONE\ntwo\nthree\nfour\nfive\n')
        store, tree = self.move(newest)
        with open(os.path.join(tree, 'src', 'cpu.c'), encoding='utf-8') as handle:
            self.assertEqual(handle.read(), 'ONE\ntwo\nthree\nfour\nfive\nours\n')
        head = git(tree, 'rev-parse', 'HEAD')
        self.assertEqual(originals.count_between(store, newest, head), 1)
        self.assertEqual(git(tree, 'show', '-s', '--format=%s', head), 'ours: a line at the end')

    def test_a_commit_that_meets_a_change_stops_goes_on_and_is_remembered(self):
        newest = commit(self.original, 'they add a line too', src__cpu_c='one\ntwo\nthree\nfour\nfive\ntheirs\n')
        with self.assertRaises(SystemExit) as stopped:
            self.move(newest)
        self.assertIn('ours: a line at the end', str(stopped.exception))
        self.assertIn('src/cpu.c', str(stopped.exception))
        tree = os.path.join(self.work, 'update', 'tiny', 'source')
        # Neither thrown away nor gone on with unless told which.
        with self.assertRaises(SystemExit):
            self.move(newest)
        with open(os.path.join(tree, 'src', 'cpu.c'), 'w', encoding='utf-8') as handle:
            handle.write('one\ntwo\nthree\nfour\nfive\ntheirs\nours\n')
        git(tree, 'add', 'src/cpu.c')
        self.move(newest, going_on=True)
        self.assertEqual(git(tree, 'show', 'HEAD:src/cpu.c'), 'one\ntwo\nthree\nfour\nfive\ntheirs\nours')
        # The same lines again, on a newer commit: solved by themselves.
        newer = commit(self.original, 'elsewhere', src__other_c='z\n')
        self.move(newer)
        self.assertEqual(git(tree, 'show', 'HEAD:src/cpu.c'), 'one\ntwo\nthree\nfour\nfive\ntheirs\nours')
        self.assertEqual(git(tree, 'rev-parse', 'HEAD~1'), newer)

    def test_work_left_in_the_tree_is_not_thrown_away(self):
        newest = commit(self.original, 'elsewhere', src__other_c='y\n')
        _, tree = self.move(newest)
        with open(os.path.join(tree, 'src', 'cpu.c'), 'a', encoding='utf-8') as handle:
            handle.write('unsaved\n')
        with self.assertRaises(SystemExit):
            self.move(newest)
        self.move(newest, again=True)
        self.assertNotIn('unsaved', git(tree, 'show', 'HEAD:src/cpu.c'))

    def test_a_core_with_no_mirror_is_the_original_itself(self):
        newest = commit(self.original, 'elsewhere', src__other_c='y\n')
        del self.manifest['mirror']
        _, tree = self.move(newest)
        self.assertEqual(git(tree, 'rev-parse', 'HEAD'), newest)


class Sources(unittest.TestCase):
    """The other projects' sources a trial is built from."""
    THEN, NOW, APART = ('%x' % n * 40 for n in range(7, 10))

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tree = folder.name
        git(self.tree, 'init', '-q')
        self.base = commit(self.tree, 'theirs', src__cpu_c='x\n')
        git(self.tree, 'update-index', '--add', '--cacheinfo', '160000,%s,third/text' % self.NOW)
        git(self.tree, 'commit', '-q', '-m', 'ours')
        os.makedirs(os.path.join(self.tree, 'third', 'text'))

    def built_from(self, **entry):
        listed = [{'path': 'third/text', 'repository': 'a/text', 'commit': self.THEN},
                  dict(path='third/text/inside', repository='a/inside', commit=self.APART, **entry)]
        origin, _ = build_core.trial_sources(self.tree, self.base, {'repository': 'them/tiny', 'submodules': listed}, None)
        return {submodule['path']: submodule['commit'] for submodule in origin['submodules']}

    def test_the_tree_says_the_commit_of_its_submodules_and_a_kept_one_stays(self):
        self.assertEqual(self.built_from(kept=True), {'third/text': self.NOW, 'third/text/inside': self.APART})

    def test_one_the_tree_does_not_know_stops_the_trial(self):
        with self.assertRaises(SystemExit):
            self.built_from()


class Compared(unittest.TestCase):
    GAME = {'game': '/g/x.iso', 'name': 'x', 'system': {'bios.bin': '/b.bin'}, 'states': ['/s/a.p2s'], 'opening': ['start', 'a'],
            'frames': 900, 'seed': 3}

    def command(self, **manifest):
        arguments = mock.Mock(host='/host', browser='open it')
        return try_update.comparison(dict(manifest, id='tiny'), '/used', '/tried', self.GAME, '/out', arguments, {'k': 'v'})

    def test_a_core_is_played_on_both_builds_with_the_same_buttons(self):
        tool, *rest = self.command()[1:]
        self.assertEqual(tool, os.path.join(originals.HERE, 'compare_builds.mjs'))
        self.assertEqual(rest, ['/used', '/tried', '/g/x.iso', '--out', '/out', '--host', '/host', '--opening', 'start,a', '--name', 'x',
                                '--frames', '900', '--seed', '3', '--system', 'bios.bin=/b.bin', '--option', 'k=v', '--browser', 'open it'])

    def test_an_emulator_that_is_no_libretro_core_brings_its_own_comparison(self):
        tool, *rest = self.command(compare='compare.mjs')[1:]
        self.assertEqual(tool, os.path.join(originals.REPO, 'cores', 'tiny', 'compare.mjs'))
        self.assertEqual(rest, ['/used', '/tried', '/g/x.iso', '--out', '/out', '--frames', '900', '--state', '/s/a.p2s',
                                '--system', 'bios.bin=/b.bin', '--option', 'k=v', '--browser', 'open it'])

    def test_the_report_says_what_the_builds_were_linked_with(self):
        def core(commit):
            return {'host': {'commit': commit * 40}}

        def alone(**tools):
            return {'host': None, 'tools': tools}
        said = try_update.linked_with
        self.assertEqual(said(core('a'), core('a')), 'the host is the same')
        self.assertEqual(said(core('a'), core('b')), 'the host is newer in the tried one (bbbbbbb against aaaaaaa)')
        self.assertEqual(said(alone(cmake='4', ninja='1'), alone(cmake='4', ninja='1')), 'it links itself, with the same tools')
        self.assertEqual(said(alone(cmake='4', ninja='1'), alone(cmake='5', ninja='1')), 'it links itself, with OTHER TOOLS: cmake')


class Taken(unittest.TestCase):
    OLD, NEW, OURS, MOVED, PART, PART_NOW = ('%x' % n * 40 for n in range(1, 7))

    def setUp(self):
        self.manifest = {
            'id': 'tiny',
            'origin': {'repository': 'them/tiny', 'commit': self.OLD, 'submodules': [{'path': 'z', 'repository': 'a/z', 'commit': self.PART}]},
            'mirror': {'repository': 'us/tiny', 'branch': 'retrolab', 'commit': self.OURS, 'changes': 2},
        }
        self.text = '# words\norigin:\n  commit: %s\n  submodules:\n    - path: z\n      commit: %s\nmirror:\n  commit: %s\n  changes: 2   # ours\n' % (
            self.OLD, self.PART, self.OURS)

    def test_the_manifest_gets_the_new_commits_and_keeps_its_words(self):
        text = accept_update.new_manifest(self.text, self.manifest, self.NEW, self.MOVED, 1, {'z': self.PART_NOW})
        self.assertEqual(text, '# words\norigin:\n  commit: %s\n  submodules:\n    - path: z\n      commit: %s\nmirror:\n  commit: %s\n  changes: 1   # ours\n' % (
            self.NEW, self.PART_NOW, self.MOVED))

    def test_a_mirror_with_no_commit_of_ours_moves_with_the_original(self):
        manifest = dict(self.manifest, origin=dict(self.manifest['origin'], submodules=[]),
                        mirror=dict(self.manifest['mirror'], commit=self.OLD, changes=0))
        words = 'origin:\n  commit: %s\n\nmirror:\n  commit: %s\n  changes: %d\n'
        text = accept_update.new_manifest(words % (self.OLD, self.OLD, 0), manifest, self.NEW, self.NEW, 0, {})
        self.assertEqual(text, words % (self.NEW, self.NEW, 0))
        text = accept_update.new_manifest(words % (self.OLD, self.OLD, 0), manifest, self.NEW, self.MOVED, 1, {})
        self.assertEqual(text, words % (self.NEW, self.MOVED, 1))
        with self.assertRaises(SystemExit):
            accept_update.new_manifest((words % (self.OLD, self.OLD, 0)) + '  commit: %s\n' % self.OLD, manifest, self.NEW, self.NEW, 0, {})

    def test_a_commit_named_twice_is_left_to_a_person(self):
        with self.assertRaises(SystemExit):
            accept_update.new_manifest(self.text + '  commit: %s\n' % self.OLD, self.manifest, self.NEW, self.MOVED, 2, {'z': self.PART})

    def test_what_was_looked_at_is_kept_by_core(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(originals, 'LOOKED_AT', os.path.join(folder, 'l.json')):
            originals.write_looked_at('b', self.OLD, '2026-01-01', 'one')
            originals.write_looked_at('a', self.NEW, '2026-01-02', 'two')
            originals.write_looked_at('b', self.NEW, '2026-01-08', 'three')
            self.assertEqual(originals.looked_at(), {
                'a': {'commit': self.NEW, 'day': '2026-01-02', 'words': 'two'},
                'b': {'commit': self.NEW, 'day': '2026-01-08', 'words': 'three'}})


if __name__ == '__main__':
    with contextlib.redirect_stdout(io.StringIO()):
        unittest.main(verbosity=1)
