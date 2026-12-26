#!/usr/bin/env python3
"""An update of one core, tried: the original's newest commit with our
changes on top, built, checked, and compared with the build in use. The
third step of the weekly update. Nothing leaves this computer.

usage: try_update.py <core id> [--onto <commit>] [--continue | --again]
                     [--jobs N] [--games <games.json>] [--app <app.json>]
                     [--browser "<command>"] [--only-compare] [--work <dir>]
                     [--host <libretrolab dir>]

  1. A working tree in <work>/update/<core>/source is put at the commit of
     our mirror, and our commits are moved onto the original's newest one
     (--onto names another). A commit of ours that meets a change it cannot
     be put on stops the command, which says the commit and the files: solve
     them in that tree, add them (git add), and run it again with
     --continue. What was solved is remembered: the next update that meets
     the same lines has them solved already (git's rerere). --again throws
     the tree away and starts over.
  2. tools/build/build_core.py builds that tree (--trial), with the
     manifest's recipe and its checks.
  3. The new build runs beside the one in use, with each game --games lists
     for the core: compare_builds.mjs. For a game marked online, the host's
     determinism test runs too: a core is offered for netplay on its word.

What it found goes to <work>/update/<core>/report.md, with the pictures of
each game beside it. --only-compare leaves the tree and the build as they
are and does the last step again.

games.json holds, for each core, the games to compare with. It names files of
whoever runs this, so it is kept out of the repository
(<work>/update/games.json):

    { "gambatte": [ { "game": "/games/x.gb",
                      "system": { "gb_bios.bin": "/bios/dmg.bin" },
                      "beside": { "x (Track 2).bin": "/games/x2.bin" },
                      "options": { "gambatte_gb_colorization": "disabled" },
                      "opening": ["start", "a"],
                      "frames": 3600, "seed": 1, "online": true } ] }

Only "game" has to be there. "opening" is what is pressed by turns in the
first seconds: an arcade game wants its coin first, ["select", "start", "a"].
An emulator that is no libretro core brings its own comparison (compare: in
its manifest, a file beside it), which presses nothing: "states" names
savestates of the build in use, made inside the game, that it goes on from.

app.json (<work>/update/app.json) says what the app that runs the cores has
of each: the build, and the options it starts it with, which a game's own
come over.

    { "gambatte": { "build": "3941e68-p0-74c907ec7f",
                    "options": { "gambatte_gb_colorization": "internal" } } }

Without it, the build in use is the newest one here of the commit the
manifest names, and a core is compared on its own defaults.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys

import originals
from build_core import imports_of, names_apart  # originals puts its folder on the path
from javascript import title_of

RERERE = ['-c', 'rerere.enabled=true', '-c', 'rerere.autoupdate=true']


def rebasing(tree):
    """Whether a tree is in the middle of moving our commits."""
    folder = originals.git(tree, 'rev-parse', '--git-dir').strip()
    folder = folder if os.path.isabs(folder) else os.path.join(tree, folder)
    return any(os.path.exists(os.path.join(folder, name)) for name in ('rebase-merge', 'rebase-apply'))


def stopped_at(tree, core):
    """What to say when a commit of ours meets a change it cannot be put on."""
    commit = originals.git(tree, 'show', '-s', '--format=%h %s', 'REBASE_HEAD', check=False).stdout.strip()
    files = originals.git(tree, 'diff', '--name-only', '--diff-filter=U').split('\n')
    raise SystemExit(
        'our commit %s cannot be put on the new source as it is. In %s:\n%s\n'
        'solve them there, git add them, and run: try_update.py %s --continue'
        % (commit or '(unknown)', tree, '\n'.join('  ' + name for name in files if name), core))


def moved_tree(manifest, store, newest, tree, going_on, again):
    """The working tree with our commits on the new source."""
    base = manifest['origin']['commit']
    ours = originals.commit_built(manifest)
    if os.path.exists(tree) and going_on:
        if rebasing(tree):
            environment = dict(os.environ, GIT_EDITOR='true')
            result = subprocess.run(['git', '-C', tree] + RERERE + ['rebase', '--continue'],
                                    capture_output=True, text=True, env=environment)
            if result.returncode != 0:
                if rebasing(tree):
                    stopped_at(tree, manifest['id'])
                raise SystemExit(result.stderr.strip()[-2000:])
        return
    if os.path.exists(tree):
        if not again:
            if rebasing(tree):
                raise SystemExit('%s is in the middle of an update: --continue goes on with it, --again starts over' % tree)
            if originals.git(tree, 'status', '--porcelain', '--untracked-files=no').strip():
                raise SystemExit('%s holds changes that are in no commit: --again throws them away' % tree)
        originals.git(store, 'worktree', 'remove', '--force', tree)
    originals.git(store, 'worktree', 'prune')
    originals.git(store, 'worktree', 'add', '--quiet', '--detach', tree, ours)
    if ours == base:
        originals.git(tree, 'checkout', '--quiet', '--detach', newest)
        return
    result = subprocess.run(['git', '-C', tree] + RERERE + ['rebase', '--onto', newest, base],
                            capture_output=True, text=True, env=dict(os.environ, GIT_EDITOR='true'))
    # What an earlier update solved is put in by itself, and the move then
    # waits only to be told to go on.
    while result.returncode != 0 and rebasing(tree) and not originals.git(tree, 'diff', '--name-only', '--diff-filter=U').strip():
        before = originals.git(tree, 'rev-parse', 'REBASE_HEAD', check=False).stdout
        result = subprocess.run(['git', '-C', tree] + RERERE + ['rebase', '--continue'],
                                capture_output=True, text=True, env=dict(os.environ, GIT_EDITOR='true'))
        if result.returncode != 0 and originals.git(tree, 'rev-parse', 'REBASE_HEAD', check=False).stdout == before:
            break
    if result.returncode != 0:
        if rebasing(tree):
            stopped_at(tree, manifest['id'])
        raise SystemExit(result.stderr.strip()[-2000:])


def build_trial(core, tree, newest, arguments):
    """Builds the tree; returns the build's folder and whether its checks passed."""
    command = [sys.executable, os.path.join(originals.REPO, 'tools', 'build', 'build_core.py'), core,
               '--trial', tree, '--original', newest, '--jobs', str(arguments.jobs),
               '--work', arguments.work, '--host', arguments.host]
    result = subprocess.run(command, capture_output=True, text=True)
    sys.stdout.write(result.stdout)
    folder = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ''
    if not os.path.isfile(os.path.join(folder, 'report.json')):
        sys.stderr.write(result.stderr[-6000:])
        raise SystemExit('the update does not build')
    return folder, result.returncode == 0


def trial_of(core, commit, work):
    """The newest trial of a commit in the work folder."""
    folder = os.path.join(work, 'out', core)
    names = [name for name in os.listdir(folder) if name.startswith(commit[:7] + '-try-')]
    if not names:
        raise SystemExit('no trial of %s is in %s: run without --only-compare' % (commit[:7], folder))
    return max((os.path.join(folder, name) for name in names), key=os.path.getmtime)


def named(files):
    return ['%s=%s' % pair for pair in (files or {}).items()]


def comparison(manifest, in_use, trial, game, out, arguments, options):
    """The command that runs one game on both builds."""
    own = manifest.get('compare')
    tool = os.path.join(originals.REPO, 'cores', manifest['id'], own) if own else os.path.join(originals.HERE, 'compare_builds.mjs')
    command = ['node', tool, in_use, trial, game['game'], '--out', out]
    if not own:
        command += ['--host', arguments.host]
        if game.get('opening'):
            command += ['--opening', ','.join(game['opening'])]
    for name in ('frames', 'after', 'limit') if own else ('name', 'frames', 'after', 'seed', 'limit'):
        if name in game:
            command += ['--%s' % name, str(game[name])]
    for word in game.get('states') or [] if own else []:
        command += ['--state', word]
    for word in named(game.get('system')):
        command += ['--system', word]
    for word in named(game.get('beside')):
        command += ['--beside', word]
    for word in named(options):
        command += ['--option', word]
    if arguments.browser:
        command += ['--browser', arguments.browser]
    return command


def compare(manifest, in_use, trial, game, number, arguments, given):
    """Runs one game on both builds; returns the lines to report."""
    core = manifest['id']
    options = dict(given, **(game.get('options') or {}))
    out = os.path.join(arguments.work, 'update', core, 'game-%d' % number)
    result = subprocess.run(comparison(manifest, in_use, trial, game, out, arguments, options), capture_output=True, text=True)
    lines = result.stdout.strip().splitlines()
    if result.returncode != 0:
        # What it says as it goes ("  [12 s] ...") is not why it failed.
        said = [line.strip() for line in result.stderr.splitlines() if line.strip() and not re.match(r'^\s+\[\d+ s\] ', line)]
        lines.append('THE COMPARISON FAILED: %s' % ' / '.join(said[:6]))
    if game.get('online'):
        with open(os.path.join(trial, 'report.json'), encoding='utf-8') as handle:
            module = json.load(handle)['module']['file']
        command = ['node', os.path.join(arguments.host, 'tests', 'determinism.mjs'), os.path.join(trial, module), game['game'],
                   '--frames', str(game.get('online_frames', 1500)), '--seeds', '1',
                   '--late-port', str(game.get('late_port', 1))]
        if manifest.get('draw_frames_run_again'):
            command.append('--draw-again')
        if 'select' in (game.get('opening') or []):
            command += ['--hold', 'select']  # no coin, no match
        for path in (game.get('system') or {}).values():
            command += ['--system', path]
        for word in named(options):
            command += ['--option', word]
        result = subprocess.run(command, capture_output=True, text=True)
        said = [line.strip() for line in result.stdout.splitlines() if line.strip().startswith('FAIL')]
        lines.append('netplay: the determinism test passes' if result.returncode == 0
                     else 'NETPLAY: THE DETERMINISM TEST FAILS: %s' % ('; '.join(said) or result.stderr.strip()[-300:]))
    return lines


def size_line(before, after):
    change = (after / before - 1) * 100
    return '%d bytes, %s%.1f%% of the build in use' % (after, '+' if change >= 0 else '', change)


def linked_with(before, after):
    """What the two builds were linked with: the host's commit in each. An
    emulator that is no libretro core links itself, with tools of its own."""
    if after['host'] is None:
        tools = {name for name in after['tools'] if after['tools'][name] != (before.get('tools') or {}).get(name)}
        return 'it links itself, with %s' % ('the same tools' if not tools else 'OTHER TOOLS: %s' % ', '.join(sorted(tools)))
    if before['host']['commit'] == after['host']['commit']:
        return 'the host is the same'
    return 'the host is newer in the tried one (%s against %s)' % (after['host']['commit'][:7], before['host']['commit'][:7])


def main():
    parser = argparse.ArgumentParser(description='Try the original\'s newest commit with our changes on top.')
    parser.add_argument('core')
    parser.add_argument('--onto', metavar='COMMIT')
    parser.add_argument('--continue', dest='going_on', action='store_true')
    parser.add_argument('--again', action='store_true')
    parser.add_argument('--only-compare', action='store_true')
    parser.add_argument('--jobs', type=int, default=8)
    parser.add_argument('--games')
    parser.add_argument('--app')
    parser.add_argument('--browser')
    parser.add_argument('--work', default=originals.WORK)
    parser.add_argument('--host', default=os.path.join(os.path.dirname(originals.REPO), 'libretrolab'))
    arguments = parser.parse_args()

    manifest = originals.manifest_of(arguments.core)
    origin = manifest['origin']
    folder = os.path.join(arguments.work, 'update', arguments.core)
    tree = os.path.join(folder, 'source')
    os.makedirs(folder, exist_ok=True)

    # ---- 1. our commits on the new source -----------------------------------
    if arguments.going_on or arguments.only_compare:
        with open(os.path.join(folder, 'trying.json'), encoding='utf-8') as handle:
            newest = json.load(handle)['onto']
        store = originals.history_of(manifest, newest, arguments.work)
    else:
        try:
            newest = arguments.onto or originals.newest_of(origin['repository'])[1]
        except LookupError as error:
            raise SystemExit('%s: %s' % (origin['repository'], error))
        store = originals.history_of(manifest, newest, arguments.work)
        newest = originals.git(store, 'rev-parse', newest + '^{commit}').strip()
        if newest == origin['commit']:
            raise SystemExit('%s is at its original\'s newest commit' % arguments.core)
        with open(os.path.join(folder, 'trying.json'), 'w', encoding='utf-8') as handle:
            json.dump({'onto': newest}, handle)
    if not arguments.only_compare:
        moved_tree(manifest, store, newest, tree, arguments.going_on, arguments.again)
    commit = originals.git(tree, 'rev-parse', 'HEAD').strip()
    carried = originals.count_between(store, newest, commit)
    had = (manifest.get('mirror') or {}).get('changes', 0)
    print('%s: %s → %s, %d of our %d commits on top' % (arguments.core, origin['commit'][:7], newest[:7], carried, had))

    # ---- 2. the build -------------------------------------------------------
    app_path = arguments.app or os.path.join(arguments.work, 'update', 'app.json')
    app = {}
    if os.path.exists(app_path):
        with open(app_path, encoding='utf-8') as handle:
            app = json.load(handle).get(arguments.core) or {}
    in_use = originals.builds_in_use(manifest, arguments.work)
    served = [path for path in in_use if os.path.basename(path) == app.get('build')]
    if not in_use:
        raise SystemExit('no build of the commit in use is in %s/out/%s: build it with tools/build/build_core.py' % (
            arguments.work, arguments.core))
    if app.get('build') and not served:
        print('The app runs %s, which is not here: the comparison is with %s, of the same commit.' % (
            app['build'], os.path.basename(in_use[0])))
    in_use = (served or in_use)[0]
    if arguments.only_compare:
        trial = trial_of(arguments.core, commit, arguments.work)
        passed = None
    else:
        trial, passed = build_trial(arguments.core, tree, newest, arguments)
    reports = []
    for path in (in_use, trial):
        with open(os.path.join(path, 'report.json'), encoding='utf-8') as handle:
            report = json.load(handle)
        # Read from the module itself: an older report has the letters the names are shortened to.
        report['imports'] = imports_of(os.path.join(path, report['wasm']['file']), os.path.join(path, report['module']['file']))
        reports.append(report)

    # ---- 3. beside the one in use -------------------------------------------
    games_path = arguments.games or os.path.join(arguments.work, 'update', 'games.json')
    games = []
    if os.path.exists(games_path):
        with open(games_path, encoding='utf-8') as handle:
            games = json.load(handle).get(arguments.core) or []
    compared = []
    for number, game in enumerate(games, 1):
        lines = compare(manifest, in_use, trial, game, number, arguments, app.get('options') or {})
        compared.append((os.path.basename(game['game']), number, lines))
        print('\n%s\n%s' % (os.path.basename(game['game']), '\n'.join('  ' + line for line in lines)))

    # ---- the report ---------------------------------------------------------
    # A build in use made before builds wrote the list of what they read has
    # none: the one just made says it nearly as well.
    compiled = originals.compiled_by(manifest, arguments.work) or originals.compiled_in(trial)
    commits = originals.commits_between(store, origin['commit'], newest)
    reaching = [one for one in commits if originals.reaches(one['files'], compiled)]
    licences = originals.by_kind(originals.difference(store, origin['commit'], newest), compiled).get(originals.LICENSED, [])
    before, after = reports
    imported = names_apart(before['imports'], after['imports'])
    brought = (['+' + title_of(piece) for piece in after['trial']['javascript_unread']]
               + ['-' + title_of(entry) for entry in after['trial']['javascript_gone']])
    text = [
        '# %s, tried on %s' % (arguments.core, datetime.date.today().isoformat()), '',
        '%s from %s to %s: %s, %d of which can change our module. %d of our %s on top%s.' % (
            origin['repository'], origin['commit'][:7], newest[:7], originals.counted(len(commits), 'commit'), len(reaching),
            carried, originals.counted(had, 'commit'),
            '' if carried == had else ' (the original has the rest now, or one was joined: read them)'),
        'Licence files that changed: %s.' % (', '.join(path for path, _ in licences) or 'none'), '',
        '## The build', '',
        '- in use: %s; tried: %s' % (before['build_id'], after['build_id']),
        '- the module: %s' % size_line(before['wasm']['bytes'], after['wasm']['bytes']),
        '- what it imports: %s' % ('; '.join(imported) and 'NOT THE SAME: %s' % ', '.join(imported) or 'the same'),
        '- the JavaScript it brings: %s' % ('; '.join(brought) and 'NOT WHAT WAS READ: %s' % '; '.join(brought) or 'what the manifest names'),
        '- how it is compiled: %s' % ('; '.join(after['trial']['options_apart']) and 'NOT THE SAME: %s' % '; '.join(after['trial']['options_apart'])
                                      or 'the same options'),
        '- %s' % linked_with(before, after),
    ]
    text += ['- check %s: %s' % (check['name'], {True: 'passed', False: 'FAILED', None: 'not run'}[check['passed']]) for check in after['checks']]
    text += ['', '## With the games', '']
    if not compared:
        text += ['No game is listed for this core in %s.' % games_path, '']
    for name, number, lines in compared:
        text += ['### %s' % name, ''] + ['- %s' % line for line in lines] + ['']
    text += ['## The commits that can change our module', '']
    text += ['- %s %s %s' % (one['commit'][:9], one['date'], re.sub(r'([<>*_`])', r'\\\1', one['subject'])) for one in reaching] or ['None.']
    report_path = os.path.join(folder, 'report.md')
    with open(report_path, 'w', encoding='utf-8') as handle:
        handle.write('\n'.join(text) + '\n')
    print('\nthe report: %s' % report_path)
    return 0 if passed is not False else 1


if __name__ == '__main__':
    sys.exit(main())
