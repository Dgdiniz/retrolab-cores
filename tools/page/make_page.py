#!/usr/bin/env python3
"""The public page of the cores: what each one is, and what its build passed.

usage: make_page.py --seals <core-seals.json> [--app <app.json>] [--work <dir>]
                    [--out <file>]

Writes CORES.md from what is already written down, so that it says nothing
nobody measured:

  - the manifests: the systems, the project and its commit, how many changes
    of ours go on top, the licence, the JavaScript a core brings;
  - the build in use of each core, in the work folder: its report, and what
    the tests found with the program free to run the factory has for it;
  - what the same build passed with the games of whoever runs this
    (tools/update/check_builds.py), which name none of them;
  - the app's seals: the browsers and systems in which a build was found to
    play the same, each held to the build by the hashes of its files.

The build in use is the one app.json says the app runs. A core with no build
here stops the page, which would leave it out in silence otherwise.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'update'))
import check_builds  # noqa: E402
import originals  # noqa: E402
from build_core import host_of  # noqa: E402  (originals puts its folder on the path)

SYSTEMS = {
    '3do': '3DO', '3ds': 'Nintendo 3DS', 'amiga': 'Amiga', 'arcade': 'Arcade machines', 'atari2600': 'Atari 2600',
    'atari5200': 'Atari 5200', 'atari7800': 'Atari 7800', 'atari8bit': 'Atari 8-bit computers', 'colecovision': 'ColecoVision',
    'dos': 'DOS', 'dreamcast': 'Dreamcast', 'gamegear': 'Game Gear', 'gb': 'Game Boy', 'gba': 'Game Boy Advance',
    'gbc': 'Game Boy Color', 'jaguar': 'Atari Jaguar', 'jaguarcd': 'Jaguar CD', 'lynx': 'Atari Lynx',
    'mastersystem': 'Master System', 'megadrive': 'Mega Drive', 'msx': 'MSX', 'n64': 'Nintendo 64', 'nds': 'Nintendo DS',
    'neogeo': 'Neo Geo', 'neogeocd': 'Neo Geo CD', 'neogeopocket': 'Neo Geo Pocket', 'nes': 'NES',
    'odyssey2': 'Odyssey 2', 'pce': 'PC Engine', 'pcecd': 'PC Engine CD', 'ps2': 'PlayStation 2', 'psp': 'PSP',
    'psx': 'PlayStation', 'saturn': 'Saturn', 'sega32x': 'Sega 32X', 'segacd': 'Sega CD', 'snes': 'Super Nintendo',
    'vb': 'Virtual Boy', 'wonderswan': 'WonderSwan', 'x68000': 'Sharp X68000',
}

# What a seal can name, in the order a person is told them.
BROWSERS = {'chrome': 'Chrome', 'edge': 'Edge', 'firefox': 'Firefox', 'safari': 'Safari'}
COMPUTERS = {'windows': 'Windows', 'mac': 'macOS', 'ios': 'iOS', 'android': 'Android', 'linux': 'Linux'}

# A column of the second table, the answers of check_builds.py it is made of, and what it means.
COLUMNS = (
    ('Starts', ('starts',), 'It opens a game and runs it.'),
    ('Picture', ('picture',), 'The picture changes as the game goes on.'),
    ('Sound', ('sound',), 'It gives samples of sound as the game goes on, and none of them is lost on the way.'),
    ('Same twice', ('twice',), 'Two runs with the same buttons give the same pictures and the same sound.'),
    ('Saved states', ('state', 'follows'),
     'A saved state that was loaded saves back to the same bytes, and the game goes on from it as it did the first time.'),
    ('Goes back', ('rollback',),
     'The game is taken back a few frames again and again, and played from there with the buttons it should have had, as an '
     'online game is when the other player\'s arrive late. It ends up where a game that never went back does.'),
)
ONLINE = ('The browsers and systems in which this very build, given the same game and the same buttons, was found to run the same, which '
          'two players online depend on.')

# What the build of an emulator that is no libretro core is checked for, by the names in its report.
OF_THE_BUILD = {'exports': 'it gives the page every function the app calls',
                'link': 'the linker turned no call in it into a trap'}


def listed(words):
    """a, b and c."""
    return ' and '.join([', '.join(words[:-1])] * (len(words) > 1) + list(words[-1:]))


def address_of(repository):
    host, name = host_of(repository)
    return 'https://%s/%s' % (host, name)


def licence_words(spdx):
    """A licence expression in words: the licences everyone knows by their names, and the rest by what it is."""
    parts = [part.strip('()').replace(' OR ', ' or ') for part in spdx.split(' AND ')]
    own = [part for part in parts if part.startswith('LicenseRef-')]
    closed = [part for part in own if part.endswith('-non-commercial')]
    known = [part for part in parts if part not in own]
    if not own:
        return ', '.join(known)
    terms = 'and parts under other terms' if known else 'its own terms'
    if closed:
        terms += ', %swhich allow no commercial use' % ('some of ' if len(closed) < len(own) else '')
    return ', '.join(known + [terms])


def seal_of(core, report, seals):
    """The seal of a build, which names its files by their hashes."""
    package = report.get('package')
    files = (package['sha256'], None) if package else (report['module']['sha256'], report['wasm']['sha256'])
    return next((seal for seal in seals if seal['id'] == core and (seal['sha256'], seal.get('wasmSha256')) == files), None)


def places_of(seal):
    """The browsers and systems of a seal; the systems with the same browsers go together."""
    places = {}
    for computer, name in COMPUTERS.items():
        browsers = tuple(said for browser, said in BROWSERS.items() if '%s-%s' % (browser, computer) in seal['environments'])
        if browsers:
            places.setdefault(browsers, []).append(name)
    if sum(len(browsers) * len(names) for browsers, names in places.items()) != len(set(seal['environments'])):
        raise SystemExit('the seal of %s names a browser or a system this page has no word for: %s' % (
            seal['id'], ', '.join(seal['environments'])))
    return '; '.join('%s, on %s' % (listed(browsers), listed(names)) for browsers, names in places.items())


def answered(names, found):
    """One cell of the second table: what every program tried says of one question. Empty when none does."""
    answers = [all(one[name] for name in names) for one in found if None not in [one[name] for name in names]]
    if not answers:
        return ''
    return {len(answers): 'yes', 0: 'no'}.get(sum(answers), 'in %d of %d' % (sum(answers), len(answers)))


def tried_with(core):
    return listed(['a program free to run'] * bool(core['own']) + [originals.counted(len(core['games']), 'game')] * bool(core['games']))


def runs_of(cores):
    """How long the runs were, the shortest and the longest."""
    frames = [one[name] for core in cores for one in core['own'] + core['games'] for name in ('frames', 'frames_online') if one.get(name)]
    return '%d to %d frames, which at 60 a second is %d to %d seconds of a game' % (
        min(frames), max(frames), min(frames) // 60, max(frames) // 60)


def row(cells):
    return '| %s |' % ' | '.join(cells)


def table(header, rows):
    return [row(header), row(['---'] * len(header))] + [row(cells) for cells in rows]


def what_it_is(core):
    """A row of the first table."""
    manifest = core['manifest']
    origin, built_from = manifest['origin'], manifest.get('mirror') or manifest['origin']
    changes = built_from.get('changes', 0)
    files = ', '.join('[%s](%s/blob/%s/%s)' % (path, address_of(built_from['repository']), built_from['commit'], path)
                      for path in manifest['license']['files'])
    return [
        '[%s](cores/%s/manifest.yaml)' % (manifest['id'], manifest['id']),
        ', '.join(SYSTEMS[system] for system in manifest['systems']),
        '[%s](%s)' % (host_of(origin['repository'])[1].split('/')[1], address_of(origin['repository'])),
        '[%s](%s/commit/%s)' % (origin['commit'][:7], address_of(origin['repository']), origin['commit']),
        '[%d](%s/compare/%s...%s)' % (changes, address_of(built_from['repository']), origin['commit'], built_from['commit'])
        if changes else 'none',
        '[%s](%s/commit/%s)' % (built_from['commit'][:7], address_of(built_from['repository']), built_from['commit']),
        '%s (%s)' % (licence_words(manifest['license']['spdx']), files),
    ]


def not_tried(cores):
    """The cores no program was tried on, each with why."""
    alone = [core for core in cores if core['report']['host'] is None]
    drawing = [core for core in cores if core['report'].get('gpu') and core not in alone]
    others = [core for core in cores if core not in alone + drawing]

    def names(some):
        return listed([core['manifest']['id'] for core in some])
    lines = []
    if drawing:
        lines.append('- %s: the core draws with the graphics card, and the tests run without one.' % names(drawing))
    if others:
        lines.append('- %s: the tests had no game they could open on %s.' % (names(others), 'them' if len(others) > 1 else 'it'))
    for core in alone:
        passed = [OF_THE_BUILD[check['name']] for check in core['report']['checks'] if check['passed']]
        lines.append('- %s: it is no libretro core, and the tests run nothing else. Its build was checked: %s.' % (
            names([core]), listed(passed)))
    return lines


def page(cores):
    """The page, in Markdown. Each core: its manifest, its report, the answers of its own program and of the games, its seal."""
    tried = [core for core in cores if core['own'] or core['games'] or core['seal']]
    left = not_tried([core for core in cores if core not in tried])
    speaking = [core['manifest']['id'] for core in cores if core['manifest'].get('javascript')]
    return '\n'.join([
        '# The cores',
        '',
        '<!-- Made by tools/page/make_page.py from what the builds and the tests wrote down. Change that, not this. -->',
        '',
        'The %d emulators built here for RetroLab, which runs them in the browser, each from its project\'s own source: what each one is, '
        'and what its build passed.' % len(cores),
        '',
        '## What each one is',
        '',
        'A core\'s name leads to its manifest, which says how it is built. Our changes are commits on top of the project\'s, under the '
        'same licence, and their number leads to them; the commit built is the last of them.',
        '',
    ] + table(['Core', 'What it runs', 'Project', 'Its commit', 'Our changes', 'Commit built', 'Licence'],
              [what_it_is(core) for core in cores]) + [
        '',
        '## What every build is held to',
        '',
        'A build stops when its source, its compiler or the options it is compiled with are not the ones written down, when it asks the '
        'page for a function its list does not name, when the files of its licence are not in its source, and when it brings JavaScript '
        'nobody read, which would run with the page\'s powers.' + (
            ' %s bring%s some, and the manifest says what each piece does.' % (listed(speaking), '' if len(speaking) > 1 else 's')
            if speaking else ''),
        '',
        '## What each one passed',
        '',
    ] + table(['Column', 'What it means'], [[name, words] for name, _, words in COLUMNS] + [['Online', ONLINE]]) + [
        '',
        'An empty cell was not checked. A program free to run is a small one written for the console; the games are not free to share, '
        'so they are counted here and not named. Each run is of %s.' % runs_of(tried),
        '',
        '*Same twice*, *Saved states* and *Goes back* are held to the last byte: a *no* there says that something differed, be it one '
        'sample of sound, and not that the game stopped.',
        '',
    ] + table(['Core'] + [name for name, _, _ in COLUMNS] + ['Online', 'Tried with'], [
        [core['manifest']['id']] + [answered(names, core['own'] + core['games']) for _, names, _ in COLUMNS]
        + [places_of(core['seal']) if core['seal'] else '', tried_with(core)] for core in tried]) + [
        '',
        '## What was not checked',
        '',
    ] + (['No test here has run a game on these:', ''] + left + ['', 'And no test here says, of any core:'] if left
         else ['No test here says, of any core:']) + [
        '',
        '- whether the picture and the sound are right. The tests compare a core with itself: they say that a game runs and repeats, not '
        'that it looks and sounds as it did on the console;',
        '- whether a game can be played to its end;',
        '- how fast it runs;',
        '- how it runs in a browser that is not in its *Online* column.',
        '',
    ])


def cores_here(seals, app, work):
    """Every core with a manifest, and what its build in use wrote down."""
    cores, left = [], list(seals)
    for manifest in originals.manifests():
        core = manifest['id']
        folder = originals.build_in_use(manifest, (app.get(core) or {}).get('build'), work)
        if not folder:
            raise SystemExit('%s: its build in use is not in %s' % (core, os.path.join(work, 'out', core)))
        found = {}
        for name in ('report', 'headless', 'determinism'):
            path = os.path.join(folder, name + '.json')
            if os.path.exists(path):
                with open(path, encoding='utf-8') as handle:
                    found[name] = json.load(handle)
        own = []
        if 'headless' in found:
            own = [dict(check_builds.found_by(found['headless'], found.get('determinism')), frames=found['headless']['frames'],
                        frames_online=(found.get('determinism') or {}).get('frames'))]
        seal = seal_of(core, found['report'], seals)
        left = [one for one in left if one is not seal]
        cores.append({'manifest': manifest, 'report': found['report'], 'own': own, 'seal': seal,
                      'games': (check_builds.record_of(found['report'], work) or {}).get('games') or []})
    for seal in left:
        print('a seal of %s is of another build, and is left out' % seal['id'])
    return cores


def main():
    parser = argparse.ArgumentParser(description='Write the public page of the cores.')
    parser.add_argument('--seals', required=True, help='the app\'s core-seals.json')
    parser.add_argument('--app')
    parser.add_argument('--work', default=originals.WORK)
    parser.add_argument('--out', default=os.path.join(originals.REPO, 'CORES.md'))
    arguments = parser.parse_args()
    with open(arguments.seals, encoding='utf-8') as handle:
        seals = json.load(handle)
    cores = cores_here(seals, originals.kept_here('app.json', arguments.work, arguments.app), arguments.work)
    with open(arguments.out, 'w', encoding='utf-8') as handle:
        handle.write(page(cores))
    print('%s: %d cores, %d of them tried with a program' % (
        arguments.out, len(cores), sum(1 for core in cores if core['own'] or core['games'])))
    return 0


if __name__ == '__main__':
    sys.exit(main())
