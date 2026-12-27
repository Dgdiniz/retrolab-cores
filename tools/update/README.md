# Keeping the cores current

The projects the cores come from go on. Once a week someone looks at what
they did and decides, core by core, what to take. All of it runs on one
computer: the one with the games. Nothing is taken by itself.

What it needs: git, Python 3 with PyYAML, Node.js 22, the Emscripten tools on
the path (`source <emsdk>/emsdk_env.sh`), and the `libretrolab` repository
beside this one. The commands are run from this repository's folder.

## The round

**1. Read.** How far each original has moved since the commit we build:

    python3 tools/update/upstream_report.py

It takes seconds. The column that matters is *Can change our module*: the
commits that touch a file our build reads, a makefile, or another project's
source the core carries. The others (translations, the project's desktop
program, its site) cannot change what we serve, whatever their number.

**2. Look.** For a core that moved, what those commits are:

    python3 tools/update/upstream_changes.py mgba
    python3 tools/update/upstream_changes.py mgba --show 80b0330
    python3 tools/update/upstream_changes.py mgba --difference

Not worth taking? Write down why, so that next week's report counts from
here:

    python3 tools/update/upstream_changes.py mgba --looked "only the scripting of its desktop program"

**3. Try.** For a core worth taking:

    python3 tools/update/try_update.py mgba --jobs 16

It puts our commits on the original's newest one, builds, runs the factory's
checks, and plays the core's games on both builds with the same buttons. It
publishes nothing. If a commit of ours meets a change it cannot be put on, it
stops and says the commit, the files and the folder: solve them there,
`git add` them, and run it again with `--continue`. The same conflict is
solved by itself the next time.

A conflict is read before it is solved: the original may now do what our
commit did, and then ours is dropped (`git rebase --skip` in that folder).
When both add something to the savestate, the original's keeps its place and
its number, and ours moves after everything of the original's, behind a mark
and a number of its own. Numbered inside the original's format, ours is read
as something else the day the original takes that number, and the core may
never come back from it.

The report is in `<work>/update/<core>/report.md`, and each game's pictures
are beside it, the build in use on the left. Look at them even when the
report says that nothing changed: they show how far the buttons took the
game, and a game that never left its title compares little. `"opening"` in
`games.json` gives the first seconds other buttons (an arcade game wants its
coin), and a game that stands still gets a press of Start.

A comparison that says nothing for three minutes is ended (`"limit"` of a
game in `games.json`, in seconds): a build that opened an older state and
never came back is reported as that.

**4. Decide.** What the report says, and what it means:

| It says | It means |
|---|---|
| `pictures: the same`, `sound: the same` | The game a player sees did not change. |
| The first apart at some frame | The console or the picture changed there. Look at the pictures: a more exact console parts from the old one with nothing wrong. |
| `SAVE MEMORY` with two sizes | Players' saves may not open: do not take it before knowing. |
| `A STATE OF THE BUILD IN USE DOES NOT OPEN` | Players' savestates of this core stop opening. It is a loss to weigh, and to say. |
| `A STATE … STOPS THE NEW ONE` | The same loss, and the core does not notice: the app must never hand it one. If the cause is a change of ours, solve it there first. |
| `BOTH BUILDS COMPLAIN` | The game may never have opened (a file of it is missing), and then the comparison says nothing: look at the pictures, and list another game. |
| `THE NEW BUILD COMPLAINS` | The original asks for something it did not ask for before, or fails where it did not. |
| `NETPLAY: THE DETERMINISM TEST FAILS` | The core cannot stay in online play as it is. |
| `OPTION GONE`, or a value gone | The app may be setting it: look there. |
| `what it imports: NOT THE SAME` | The core asks the page for something else. Each name is a function of the compiler's, or one whose body is JavaScript: a file, a clock, a socket. Know why before taking it. |
| `the JavaScript it brings: NOT WHAT WAS READ` | It runs with the page's powers. Each new piece is in the trial's `report.json` (`javascript_unread`), whole or by its path in the source: read it, and name it in the manifest (`javascript:`) with what it is for. The next step refuses it until then. |
| `how it is compiled: NOT THE SAME` | The makefile asks the compiler for something else, or its test of an option failed. An optimization that is gone costs speed in every game: find out why before anything else. |
| A licence file changed | Read it before anything else. |
| A frame takes much longer | Measure again with nothing else running (`--only-compare`), then weigh: one run may be 10% off. |

Whoever answers for the cores says yes or no.

**5. Take.** After the yes, and only then, because it publishes:

    python3 tools/update/accept_update.py mgba          # what it would do
    python3 tools/update/accept_update.py mgba --go

It marks the commit in use with a tag on our mirror, moves the `retrolab`
branch to the one that was tried, writes the manifest and the lock, and
builds again from the mirror: the module has to be, byte for byte, the one
that was tried. What is left is a commit here (go over the words of the
manifest first), its push, and putting the build in the app, from the app's
folder:

    npm run cores:adopt -- mgba --states open --dry-run
    npm run cores:adopt -- mgba --states open

`--states` is what the report said of the players' savestates: `open`, or
`refused` when one of the build in use does not open in the new one, and the
app then says so instead of handing it to the core. The command sends the
package to the server the app takes its cores from, under a name that was
never used there, reads it back, and points the app's catalog, its record of
hashes and its licences page at it. The app's own tests and a commit there
finish it. It refuses a build whose host cannot do what the app's catalog
promises of the core, a keyboard or a stick: such a build runs, and what it
lacks is missing in silence. Build it again with today's `libretrolab`.

**6. Write down what it passes.** Once the app has the build, from the app's
folder and then from this one:

    npm run --silent cores:in-use > ~/cores/work/update/app.json

    python3 tools/update/check_builds.py
    python3 tools/page/make_page.py --seals <the app's folder>/src/services/systems/core-seals.json

The first says what the app runs now. The second plays the core's games on the
new build, seconds or minutes each, and keeps what it passed. The third makes
`CORES.md`, the page anyone can read, from that, from what the builds wrote
down, and from the browsers the app has a seal for. Read what changed in it,
and commit it.

## What is kept, and where

Everything is under the work folder, `~/cores/work` unless `--work` says
otherwise:

- `out/<core>/`: the builds. `compiled.json` in each is the list of the
  source's files its compiler read, which is how the report tells a change
  that reaches us. A build made before that list existed has none: the
  report says so, and building the core once makes it.
- `update/git/`: each original's history, and ours. Safe to delete: it is
  brought again.
- `update/<core>/`: the tree, the report and the pictures of the last try.
- `update/reports/`: the table of each round.
- `update/games.json`: the games each core is compared with. It names files
  of whoever runs this, so it never goes into the repository. Its form is in
  `try_update.py`.
- `update/checked/`: what the build in use of each core passed with those
  games. Each record names its build by its hashes, and no game.
- `update/app.json`: what the app runs: each core's build, and the options it
  starts it with. The app writes it (`npm run --silent cores:in-use` there).
  Without it a core is compared on its own defaults, which are not what
  players have.

In the repository, `looked_at.json` keeps, for each core, the last commit
someone looked at, the day, and what was decided.

## The cores that draw with the graphics card

`azahar`, `flycast`, `mednafen_psx_hw`, `mupen64plus_next`, `parallel_n64` and
`ppsspp` draw in a page. `compare_builds.mjs` serves the page and waits for its
answer:
`--browser "<command>"` names a command that opens an address in a browser
with a graphics card, which `try_update.py` passes on. A core that can also
draw by the processor (`mednafen_psx_hw`) has games listed both ways, by
their `"options"`.

## The emulator that is no libretro core

`pcsx2` has no host to drive it, so it brings its own comparison,
`cores/pcsx2/compare.mjs`, which `try_update.py` finds by the manifest's
`compare:`. It presses no button: the console runs in threads of its own, which
take a press a frame sooner or later from one run to the next. It compares the
console's start and the game's opening, then what follows a savestate, which is
also how it learns whether players' states still open. To compare a game from
inside, list savestates of the build in use in `games.json`:

    { "pcsx2": [ { "game": "/games/x.iso",
                   "system": { "bios.bin": "/bios/ps2.bin" },
                   "states": [ "/states/x-first-room.p2s" ] } ] }

The build in use runs everything twice, and a frame in which it does not repeat
itself is left to the pictures. It needs a browser with WebGPU and a graphics
card.

The app takes it as one archive, and it refuses by itself a savestate it cannot
read, so `cores:adopt` has no `--states` for it:

    npm run cores:adopt -- pcsx2 --dry-run
    npm run cores:adopt -- pcsx2

## The tests of these commands

    python3 tools/update/test_update.py
    python3 tools/update/test_check_builds.py
    node --test tools/update/side_by_side.test.mjs
    python3 tools/page/test_page.py
    python3 tools/build/test_build_core.py
    python3 tools/build/test_files_read.py
    python3 tools/build/test_javascript.py
    python3 tools/build/test_standalone.py
