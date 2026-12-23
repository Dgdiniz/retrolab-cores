# retrolab-cores

Builds emulator cores for the browser from their original projects.

Each core is compiled as a library with what its project ships (a makefile,
or CMake files), linked with libretrolab's host (the small layer that
answers the core in libretro's terms, in the `libretrolab` repository; the
frontend is the app that runs the module) into one WebAssembly module,
checked, and written
out with a report and the source it was built from. No RetroArch is linked
in.

## Layout

- `cores/<id>/manifest.yaml` says what to build: the original repository and
  commit (`origin`; a repository is `owner/name` on GitHub, or has its host
  before it, as in `codeberg.org/owner/name`); the core's mirror, a fork of
  the original whose `retrolab` branch carries our changes, one commit each,
  and the commit of it to build (`mirror`); how the project's makefile or
  CMake files are called, which Emscripten ports (libraries the compiler
  ships, such as zlib) its sources include when they compile, compiler options
  the core needs beyond its makefile's (given to every compile through
  `EMCC_CFLAGS`; one set in the terminal is ignored), how the module is
  linked, whether the core draws with the graphics card (`gpu`: the module
  then gives it OpenGL ES 3.0 by WebGL 2, on a canvas the page hands over),
  the files of its own source the core reads from its system folder
  and is free to ship with (`system_files`, put in the module there), the
  licence, and a game free to run when there is one.
- `cores/<id>/lock.json` says what a build must find: the SHA-256 of each
  source archive, the toolchain, and the list of what the module imports. A
  build that finds something else stops.
- `patches/<id>/`, when a core has one, holds a change that is not on a
  mirror yet, one file each, applied in order, opening with what it
  changes, why, and how that was measured. None does today: every change is
  a commit on a mirror.
- `packages/` holds our changes to the two cores RetroLab serves as
  packages built by hand, not by this factory: Flycast and PCSX2.
- `tools/build/` builds: `build_core.py` is the one command;
  `gather_objects.sh` stands where a makefile would link; `link_module.sh`
  links a core with the host.
- `tools/freeze/` records and copies the packages in use before this
  repository built any.
- `tools/update/` is the part of keeping the cores current that only reads:
  `upstream_report.py` asks the service each original is on (GitHub, or
  Codeberg) how many commits its default branch holds beyond the commit we
  build, and from when. The workflow `upstream-report.yml` runs it every
  Monday and writes the table into the run's summary.
- `tools/lab/` is for trying a built core by hand: a local page to play on
  and a match of two players through a netplay engine (these two run only
  inside the RetroLab application, whose code is not public), a tool that
  says where two states differ after a rollback, a probe of whether a loaded
  state brings the save memory back, a tool that loads one build's state
  into another build, a comparison of one match across JavaScript engines,
  the debugging trial on mGBA, and `try_recipe.py`, a first look at a core
  that has no manifest yet: it compiles the core from a source archive,
  links it with the host and runs the checks, and says how far it got.

## Building a core

With the Emscripten tools on the path, and the `libretrolab` repository
beside this one:

    python3 tools/build/build_core.py fceumm

The artifact goes to `~/cores/work/out/<id>/<build id>/` unless `--work`
says otherwise: the module (`.mjs` and `.wasm`), `report.json`, and
`source/` with the source archives and the patches applied. The build id is
the commit, the number of patches, and a summary of everything that went
in: the commit, the patches, the host, the libretro header, the toolchain
and the arguments. A build of the same manifest gives the same bytes
whenever it is made: a core that writes the time it was compiled into
itself is given the time of its commit instead. With a mirror, the build
first counts how far the mirror's commit is from the original's, and stops
unless it carries exactly the manifest's count of our commits and leaves out
nothing of the original. GitHub counts when it holds both; otherwise the
build fetches both histories into a local repository (`git/` in the work
folder) and git counts.

The first build of a manifest, and a build after a change that was meant,
write the lock:

    python3 tools/build/build_core.py fceumm --record

## On GitHub

The same command runs on GitHub Actions (`.github/workflows/build-cores.yml`)
whenever a manifest, a patch or the build tools change, and by hand from the
Actions tab, for one core or for all. Each core builds in a job of its own on
a standard Linux machine, with the Emscripten version the locks name. A build
runs the core's own makefiles, so the job holds no secret and its token can
only read. The run's summary gives, for each core, the build id, the SHA-256
of the module, the checks, and the time, memory and disk the build took; the
run keeps the artifact (the module, the report and the sources) for as long
as GitHub keeps a run's files.

## What is not here

No game, no BIOS and no core's source: sources are fetched from the
original projects, and games used to measure stay on the computer of whoever
measures.

## Licence

MIT (`LICENSE`), except any file under `patches/` and `packages/`: each one
changes the code of the core it is named after and is under that core's
licence, which the core's manifest (or `packages/README.md`) names. Our
commits on each mirror are under the licence of that core too.
