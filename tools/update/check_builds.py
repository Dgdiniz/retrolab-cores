#!/usr/bin/env python3
"""What the builds in use pass with the games of whoever runs this.

usage: check_builds.py [<core id>...] [--again] [--jobs N] [--limit <seconds>]
                       [--games <games.json>] [--app <app.json>] [--work <dir>]
                       [--host <libretrolab dir>]

A build is checked as it is made, when somebody wrote a program for its
console that is free to run. Many consoles have none, and a small program asks
less of a console than a game does. This runs two of libretrolab's tests on
the build in use, with each game games.json lists for the core (try_update.py
says how that file is written): headless.mjs starts the game, looks at the
picture and the samples it gives, and goes back to a state; determinism.mjs
plays it as an online session does, going back some frames again and again.
It takes from ten seconds to some minutes a game.

What a build passed goes to <work>/update/checked/<core>.json, which says
which build it was, by its hashes, and nothing of the games but how many they
are: the public page is made from it (tools/page/make_page.py). With no core
named, the ones whose build in use has no such record yet are tried; --again
tries every one.

The tests run without a browser, so without a graphics card and with the
system files in one folder. A game that asks for more is said here, and is in
no record. Neither is one the core refuses to open, for that says nothing of
the build until somebody looks: the file may be no game, or the list may lack
one of the console's own files.
"""
import argparse
import concurrent.futures
import datetime
import json
import os
import subprocess
import sys
import tempfile

import originals
from build_core import run  # originals puts its folder on the path

NOT_DONE = 'it was not done'
REFUSED = 'rl_load_game failed'


def words_of_a_game(game, options):
    """What either test is told of a game: the files of its console and the options of its core."""
    words = []
    for path in (game.get('system') or {}).values():
        words += ['--system', path]
    for pair in options.items():
        words += ['--option', '%s=%s' % pair]
    return words


def words_of_a_session(manifest, game, options):
    """What determinism.mjs is told of a game, to play it as an online session of the app does."""
    return (words_of_a_game(game, options) + ['--late-port', str(game.get('late_port', 1))]
            + ['--draw-again'] * bool(manifest.get('draw_frames_run_again'))
            + ['--hold', 'select'] * ('select' in (game.get('opening') or [])))  # no coin, no match


def record_path(work, core):
    return os.path.join(work, 'update', 'checked', '%s.json' % core)


def record_of(report, work):
    """What the build of a report passed with the games here; None when that is of another build, or was never tried."""
    path = record_path(work, report['id'])
    if not os.path.exists(path):
        return None
    with open(path, encoding='utf-8') as handle:
        record = json.load(handle)
    same = all(record[part] == report[part]['sha256'] for part in ('module', 'wasm'))
    return record if same else None


def found_by(headless, determinism):
    """What the two tests found, as answers to what a reader asks. An answer is
    None when its test gave none."""
    checks = (headless or {}).get('checks') or {}

    def every(*names):
        return all(checks[name] for name in names) if checks else None
    return {
        'starts': bool(headless),
        'picture': every('the picture changes over the run'),
        'sound': every('no sample was dropped') and headless['samples'] > 0 if checks else None,
        'twice': every('two runs give the same pictures and samples'),
        'state': every('a loaded state saves back to the same bytes'),
        'follows': every('what follows a loaded state repeats', 'the machine ends in the same state after the replay'),
        'unseen': every('frames run without picture or sound leave the same state', 'and the same frames follow them'),
        'rollback': not any(match[kind] for match in determinism['matches']
                            for kind in ('stateMismatches', 'unstableBytes', 'pictureMismatches', 'soundMismatches'))
                    if determinism else None,
    }


def answers_of_a_stop(why, report):
    """What it answers when the first test stopped before its end. None when that is no word on the build."""
    answers = found_by(None, None)
    if why.endswith(('rl_state_save failed', 'rl_state_load failed')):
        return dict(answers, starts=True, state=False)  # half of the frames had run by then
    # One that draws with a graphics card may do anything where there is none.
    return None if why.startswith(NOT_DONE) or why.endswith(REFUSED) or report.get('gpu') else answers


def tested(command, limit):
    """Runs one of the tests, which writes what it found; gives that, or why there is none."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, 'found.json')
        try:
            result = subprocess.run(command + ['--json', path], capture_output=True, text=True, timeout=limit)
        except subprocess.TimeoutExpired:
            return None, '%s after %d s' % (NOT_DONE, limit)
        if not os.path.exists(path):
            said = [line.strip() for line in result.stderr.splitlines() if 'Error' in line]
            return None, (said or result.stderr.strip().splitlines() or ['it said nothing'])[-1][:200]
        with open(path, encoding='utf-8') as handle:
            return json.load(handle), None


def out_of_reach(game):
    """Why these tests cannot run a game as it is listed; None when they can."""
    if game.get('beside'):
        return 'it is made of several files'
    if any('/' in name for name in game.get('system') or {}):
        return 'its core reads its system files from a folder of their own'
    return None


def try_game(manifest, build, game, options, arguments):
    """Both tests with one game: what goes in the record, and what to say here."""
    module = os.path.join(build['folder'], build['report']['module']['file'])
    tests = os.path.join(arguments.host, 'tests')
    options = dict(options, **(game.get('options') or {}))
    frames = game.get('frames', 1200)
    headless, why = tested(['node', os.path.join(tests, 'headless.mjs'), module, game['game'], '--frames', str(frames),
                            '--short-lived-states'] + words_of_a_game(game, options), arguments.limit)
    if not headless:
        answers = answers_of_a_stop(why, build['report'])
        said = 'left out, the core refused it' if why.endswith(REFUSED) else 'the first test stopped: %s' % why
        return answers and {'frames': frames, **answers}, said
    # The one whose buttons arrive late is the first player, whom every game listens to.
    frames_online = game.get('online_frames', max(frames, 1500))
    determinism, why = tested(['node', os.path.join(tests, 'determinism.mjs'), module, game['game'], '--frames', str(frames_online),
                               '--seeds', '1'] + words_of_a_session(manifest, dict({'late_port': 0}, **game), options), arguments.limit)
    found = found_by(headless, determinism)
    failed = [name for name, answer in found.items() if answer is False]
    said = 'passed' if not failed else 'NOT PASSED: %s' % ', '.join(failed)
    return {'frames': frames, 'frames_online': frames_online if determinism else None, **found}, said + (
        '' if determinism else '; the second test: %s' % why)


def builds_to_try(arguments, app):
    """The builds in use of the cores asked about, with their reports."""
    builds = []
    for manifest in originals.manifests():
        core = manifest['id']
        if arguments.cores and core not in arguments.cores:
            continue
        folder = originals.build_in_use(manifest, (app.get(core) or {}).get('build'), arguments.work)
        if not folder:
            print('%s: its build in use is not here' % core)
            continue
        with open(os.path.join(folder, 'report.json'), encoding='utf-8') as handle:
            report = json.load(handle)
        if report['host'] is None:
            continue  # no libretro core: these tests run none
        if record_of(report, arguments.work) and not arguments.again:
            print('%s %s: tried already' % (core, report['build_id']))
            continue
        builds.append({'manifest': manifest, 'folder': folder, 'report': report})
    return builds


def main():
    parser = argparse.ArgumentParser(description='Try the builds in use with the games listed here.')
    parser.add_argument('cores', nargs='*')
    parser.add_argument('--again', action='store_true')
    parser.add_argument('--jobs', type=int, default=2, help='games tried at once')
    parser.add_argument('--limit', type=int, default=1200, help='seconds one test may take')
    parser.add_argument('--games')
    parser.add_argument('--app')
    parser.add_argument('--work', default=originals.WORK)
    parser.add_argument('--host', default=os.path.join(os.path.dirname(originals.REPO), 'libretrolab'))
    arguments = parser.parse_args()
    for core in arguments.cores:
        originals.manifest_of(core)  # a name with no manifest stops here
    games = originals.kept_here('games.json', arguments.work, arguments.games)
    app = originals.kept_here('app.json', arguments.work, arguments.app)
    tests = run(['git', 'log', '-1', '--format=%H', '--', 'tests'], cwd=arguments.host).strip()

    with concurrent.futures.ThreadPoolExecutor(max_workers=arguments.jobs) as pool:
        trying = []
        for build in builds_to_try(arguments, app):
            core, seen, runs = build['report']['id'], set(), []
            for game in games.get(core) or []:
                # A core that draws both ways has a game listed twice, to be compared both ways.
                if build['report'].get('gpu') and game['game'] in seen:
                    continue
                seen.add(game['game'])
                why = out_of_reach(game)
                if why:
                    print('%s, %s: left out, %s' % (core, os.path.basename(game['game']), why))
                    continue
                runs.append((game, pool.submit(try_game, build['manifest'], build, game,
                                               (app.get(core) or {}).get('options') or {}, arguments)))
            trying.append((build['report'], runs))
        for report, runs in trying:
            found = []
            for game, one in runs:
                answers, said = one.result()
                print('%s %s, %s: %s' % (report['id'], report['build_id'], os.path.basename(game['game']), said), flush=True)
                found += [answers] if answers else []
            if not found:
                continue
            path = record_path(arguments.work, report['id'])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as handle:
                json.dump({'build_id': report['build_id'], 'module': report['module']['sha256'], 'wasm': report['wasm']['sha256'],
                           'on': datetime.date.today().isoformat(), 'tests': tests, 'games': found}, handle, indent=2)
                handle.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
