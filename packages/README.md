# Packages

Before this factory built them, two of the cores RetroLab serves were
packages built by hand from other projects' ports to the browser, each with
one change of ours. The site serves them until it takes the factory's builds
of both (`cores/flycast` and `cores/pcsx2`). The changes are here, in a
folder named after the core, each under the licence of the code it changes.

## Flycast (Dreamcast)

The package links Flycast (`flyinghead/flycast` at `2c48c0188a2a`) through
its port to the browser, `nasomers/flycast-wasm` at `16e9c7b4b706`, with
EmulatorJS's build of RetroArch (`EmulatorJS/RetroArch` at `170ffa717026`).

`flycast/gl_override.js` is flycast-wasm's `build/gl_override.js` with one
change: asked for `GL_EXTENSIONS`, it answers an empty string without asking
WebGL, where the original asked WebGL a name WebGL does not have and left an
error pending that made RetroArch's video driver refuse to open. The build
takes it through the variable flycast-wasm's script already reads:

    GL_OVERRIDE=<this folder>/flycast/gl_override.js bash build-retrolab.sh

GNU GPL version 2, as flycast-wasm and Flycast.

## PCSX2 (PlayStation 2)

The package is TabStationToo (`TabStationToo/TabStationToo` at
`c53f021af984`), a port of PCSX2 to the browser.

`pcsx2/pause-reset.patch`, applied at that commit with `git apply`, adds to
`pcsx2-wasm/Main.cpp` and `pcsx2-wasm/CMakeLists.txt` functions to pause
and resume the machine and to press the console's reset button, and lets the
internal resolution go up to four times the console's. In the factory's
build the same changes are commits on our mirror.

GNU GPL version 3, as TabStationToo.
