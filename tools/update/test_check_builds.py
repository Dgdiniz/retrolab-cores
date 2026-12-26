#!/usr/bin/env python3
"""check_builds.py, tried with two small programs in the place of libretrolab's
tests, which write what those write.

usage: python3 tools/update/test_check_builds.py
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_builds  # noqa: E402
import originals  # noqa: E402

PASSED = {name: True for name in (
    'two runs give the same pictures and samples', 'a loaded state saves back to the same bytes', 'what follows a loaded state repeats',
    'the machine ends in the same state after the replay', 'frames run without picture or sound leave the same state',
    'and the same frames follow them', 'the picture changes over the run', 'no sample was dropped')}
ALIKE = {'stateMismatches': [], 'unstableBytes': [], 'pictureMismatches': [], 'soundMismatches': []}
QUESTIONS = ('starts', 'picture', 'sound', 'twice', 'state', 'follows', 'unseen', 'rollback')


def headless(samples=1000, **failed):
    """What headless.mjs writes, with the checks named here (an underscore for a space) as they are given."""
    return {'samples': samples, 'frames': 1200, 'checks': dict(PASSED, **{name.replace('_', ' '): ok for name, ok in failed.items()})}


def no(found):
    return [name for name, answer in found.items() if answer is False]


class Answers(unittest.TestCase):
    def test_a_build_that_passes_both_answers_every_question(self):
        self.assertEqual(check_builds.found_by(headless(), {'matches': [ALIKE, ALIKE]}), dict.fromkeys(QUESTIONS, True))

    def test_what_failed_is_the_answer_to_its_own_question(self):
        found = check_builds.found_by
        self.assertEqual(no(found(headless(no_sample_was_dropped=False), None)), ['sound'])
        self.assertEqual(no(found(headless(samples=0), None)), ['sound'])
        self.assertEqual(no(found(headless(the_machine_ends_in_the_same_state_after_the_replay=False), None)), ['follows'])
        self.assertEqual(no(found(headless(), {'matches': [ALIKE, dict(ALIKE, soundMismatches=[7])]})), ['rollback'])

    def test_a_test_that_did_not_run_answers_nothing(self):
        self.assertIsNone(check_builds.found_by(headless(), None)['rollback'])
        self.assertEqual(check_builds.found_by(None, None), dict(dict.fromkeys(QUESTIONS), starts=False))

    def test_a_core_that_falls_does_not_start_and_one_whose_state_is_refused_did(self):
        answers = check_builds.answers_of_a_stop
        self.assertEqual(answers('RuntimeError: unreachable', {}), dict(dict.fromkeys(QUESTIONS), starts=False))
        self.assertEqual(answers('Error: rl_state_load failed', {}), dict(dict.fromkeys(QUESTIONS), starts=True, state=False))

    def test_a_refused_game_a_slow_core_and_one_with_no_card_to_draw_with_get_no_answer(self):
        answers = check_builds.answers_of_a_stop
        self.assertIsNone(answers('Error: rl_load_game failed', {}))
        self.assertIsNone(answers('%s after 9 s' % check_builds.NOT_DONE, {}))
        self.assertIsNone(answers('RuntimeError: unreachable', {'gpu': True}))


class Asked(unittest.TestCase):
    def test_a_session_is_played_as_the_app_plays_one(self):
        words = check_builds.words_of_a_session
        game = {'system': {'a.bin': '/bios/a.bin'}, 'opening': ['select', 'start']}
        self.assertEqual(words({'draw_frames_run_again': True}, game, {'k': 'v'}), [
            '--system', '/bios/a.bin', '--option', 'k=v', '--late-port', '1', '--draw-again', '--hold', 'select'])
        self.assertEqual(words({}, {'late_port': 0}, {}), ['--late-port', '0'])

    def test_a_game_these_tests_cannot_be_given_says_why(self):
        self.assertIsNone(check_builds.out_of_reach({'game': '/g/x.bin', 'system': {'a.bin': '/bios/a.bin'}}))
        self.assertIn('several files', check_builds.out_of_reach({'game': '/g/x.cue', 'beside': ['/g/x.bin']}))
        self.assertIn('a folder', check_builds.out_of_reach({'game': '/g/x.chd', 'system': {'neocd/a.bin': '/bios/a.bin'}}))


class OnBuilds(unittest.TestCase):
    """A factory with one core, two builds of it, and a libretrolab whose tests say what they are told to."""
    COMMIT, OTHER = 'a' * 40, 'b' * 40

    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.work, self.host = os.path.join(held.name, 'work'), os.path.join(held.name, 'host')
        self.manifest = {'id': 'tiny', 'origin': {'repository': 'them/tiny', 'commit': self.COMMIT}}
        patch = mock.patch.object(originals, 'manifests', lambda: [self.manifest])
        patch.start()
        self.addCleanup(patch.stop)
        self.older = self.build('one', 100)
        self.newer = self.build('two', 200)
        self.build('three', 300, commit=self.OTHER)
        os.makedirs(os.path.join(self.host, 'tests'))
        subprocess.run(['git', 'init', '-q', self.host], check=True)
        self.says('headless', headless())
        self.says('determinism', {'frames': 1500, 'matches': [ALIKE]})
        subprocess.run(['git', '-C', self.host, 'add', '-A'], check=True)
        subprocess.run(['git', '-C', self.host, '-c', 'user.name=T', '-c', 'user.email=t@example.com', 'commit', '-q', '-m', 'tests'], check=True)

    def build(self, name, when, commit=COMMIT):
        folder = os.path.join(self.work, 'out', 'tiny', '%s-p0-%s' % (commit[:7], name))
        os.makedirs(folder)
        path = os.path.join(folder, 'report.json')
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump({'id': 'tiny', 'build_id': os.path.basename(folder), 'origin': {'commit': commit}, 'host': {'commit': 'c'},
                       'module': {'file': 'tiny.mjs', 'sha256': 'module ' + name}, 'wasm': {'sha256': 'wasm ' + name}}, handle)
        os.utime(path, (when, when))
        return folder

    def says(self, test, found):
        """A test that writes this, or stops with these words."""
        written = 'writeFileSync(process.argv[process.argv.indexOf("--json") + 1], %s)' % json.dumps(json.dumps(found))
        with open(os.path.join(self.host, 'tests', test + '.mjs'), 'w', encoding='utf-8') as handle:
            handle.write(textwrap.dedent('''\
                import { writeFileSync } from 'node:fs'
                console.error('Error: only a line of the core')
                %s
            ''') % ('throw new Error(%s)' % json.dumps(found) if isinstance(found, str) else written))

    def check(self, *words, games=({'game': '/games/A Name.bin'},), app=None):
        for name, data in (('games.json', {'tiny': list(games)}), ('app.json', app or {})):
            os.makedirs(os.path.join(self.work, 'update'), exist_ok=True)
            with open(os.path.join(self.work, 'update', name), 'w', encoding='utf-8') as handle:
                json.dump(data, handle)
        printed = io.StringIO()
        with mock.patch.object(sys, 'argv', ['check_builds.py', '--work', self.work, '--host', self.host] + list(words)):
            with contextlib.redirect_stdout(printed):
                self.assertEqual(check_builds.main(), 0)
        return printed.getvalue()

    def record(self, folder):
        with open(os.path.join(folder, 'report.json'), encoding='utf-8') as handle:
            return check_builds.record_of(json.load(handle), self.work)

    def test_the_build_in_use_is_the_one_the_app_says_and_the_newest_without_it(self):
        use = originals.build_in_use
        self.assertEqual(use(self.manifest, os.path.basename(self.older), self.work), self.older)
        self.assertEqual(use(self.manifest, None, self.work), self.newer)
        self.assertEqual(use(self.manifest, 'one that is not here', self.work), self.newer)
        self.assertIsNone(use(dict(self.manifest, id='other'), None, self.work))

    def test_what_is_of_whoever_runs_this_may_not_be_there(self):
        self.assertEqual(originals.kept_here('games.json', self.work), {})
        path = os.path.join(self.work, 'elsewhere.json')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('{"tiny": []}')
        self.assertEqual(originals.kept_here('games.json', self.work, path), {'tiny': []})

    def test_the_record_says_which_build_passed_what_and_names_no_game(self):
        said = self.check(app={'tiny': {'build': os.path.basename(self.older)}})
        self.assertIn('A Name.bin: passed', said)
        record = self.record(self.older)
        self.assertEqual(record['games'], [dict(dict.fromkeys(QUESTIONS, True), frames=1200, frames_online=1500)])
        self.assertNotIn('Name', json.dumps(record))
        self.assertRegex(record['tests'], '^[0-9a-f]{40}$')
        # It is of that build, and of no other.
        self.assertIsNone(self.record(self.newer))

    def test_a_build_with_a_record_is_tried_again_only_when_asked(self):
        self.check()
        self.says('headless', 'rl_state_load failed')
        self.assertIn('tried already', self.check())
        self.assertTrue(self.record(self.newer)['games'][0]['state'])
        self.assertIn('the first test stopped: Error: rl_state_load failed', self.check('--again'))
        self.assertEqual(self.record(self.newer)['games'], [dict(dict.fromkeys(QUESTIONS), starts=True, state=False, frames=1200)])

    def test_a_second_test_that_stops_leaves_its_question_open(self):
        self.says('determinism', 'rl_load_game failed')
        self.assertIn('passed; the second test: Error: rl_load_game failed', self.check())
        found, = self.record(self.newer)['games']
        self.assertEqual((found['starts'], found['rollback'], found['frames_online']), (True, None, None))

    def test_a_game_out_of_reach_or_refused_leaves_no_record(self):
        self.assertIn('left out, it is made of several files', self.check(games=[{'game': '/g/x.cue', 'beside': ['/g/x.bin']}]))
        self.says('headless', 'rl_load_game failed')
        self.assertIn('A Name.bin: left out, the core refused it', self.check())
        self.assertIsNone(self.record(self.newer))


if __name__ == '__main__':
    unittest.main(verbosity=1)
