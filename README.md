# retrolab-cores

Builds emulator cores for the browser from their original projects.

Each core is compiled as a library with what its project ships (a makefile,
or CMake files), linked with a small libretro frontend (the *host*, in the
`libretrolab` repository) into one WebAssembly module, checked, and written
out with a report and the source it was built from. No RetroArch is linked
in.

## Layout

- `cores/<id>/manifest.yaml` says what to build: the original repository
  and commit, our patches, how the project's makefile or CMake files are
  called, how the module is linked, the licence, and a game free to run when
  there is one.
- `cores/<id>/lock.json` says what a build must find: the SHA-256 of each
  source archive, the toolchain, and the list of what the module imports. A
  build that finds something else stops.
- `patches/<id>/` holds our changes to a core, one file each, applied in
  order. Each file opens with what it changes, why, and how that was
  measured.
- `tools/build/` builds: `build_core.py` is the one command;
  `gather_objects.sh` stands where a makefile would link; `link_module.sh`
  links a core with the host.
- `tools/freeze/` records and copies the packages in use before this
  repository built any.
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
itself is given the time of its commit instead.

The first build of a manifest, and a build after a change that was meant,
write the lock:

    python3 tools/build/build_core.py fceumm --record

## What is not here

No game, no BIOS and no core's source: sources are fetched from the
original projects, and games used to measure stay on the computer of whoever
measures.

## Licence

MIT (`LICENSE`), except the files under `patches/`: each one changes the code
of the core it is named after and is under that core's licence, which the
core's manifest names.
