#!/usr/bin/env bash
# Builds the original Beetle PSX for the GPU trial, outside the factory: the
# module the lab page runs to see a core draw with the graphics card through
# the host.
#
# usage: build_beetle_trial.sh <soft|gl> <source archive> <work dir> <out dir>
#
#   soft  the software renderer only (HAVE_OPENGL=0): mednafen_psx_rl.mjs
#   gl    the OpenGL ES 3 renderer as well (HAVE_OPENGL=1; the makefile's
#         browser section turns on GLES3): mednafen_psx_hw_rl.mjs, linked for
#         WebGL 2 with the host's graphics support
#
# The trial built the original at commit 9abc37568a1a4d242bfc911c4e4dbcb7de4f2f86:
#   curl -L -o beetle.tar.gz \
#     https://codeload.github.com/libretro/beetle-psx-libretro/tar.gz/9abc37568a1a4d242bfc911c4e4dbcb7de4f2f86
#
# Two things the original needs in the browser that its build does not give,
# done here until the core has a fork and a manifest:
#
# - Makefile.common compiles mc_async.c and rhi/rhi_tt.c on every platform,
#   and the thread and queue code they call only when NEED_THREADING=1, which
#   the browser section turns off. Those four files are compiled here and
#   added to the archive. Without -pthread sthread_create fails, and the
#   memory card is written inline, the fallback mc_async.c describes.
# - The GL renderer leaves texture unit 1 holding fb_out, its draw target,
#   when no HD texture is in use; the command shader has a sampler on unit 1
#   (hd_texture). A desktop driver lets that pass while the shader does not
#   read it; WebGL refuses every such draw as a feedback loop, and nothing is
#   drawn. The gl build clears unit 1 at the start of the command draw.
#
# Run it where the Emscripten tools are on the path (emsdk_env.sh).
set -euo pipefail
variant="$1"; archive="$2"; work="$3"; out="$4"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cores_repo="$(cd "$here/../../.." && pwd)"
host="${RL_HOST_DIR:-$cores_repo/../libretrolab/host}"
gather="$cores_repo/tools/build/gather_objects.sh"

case "$variant" in
  soft) core=mednafen_psx;    args=(HAVE_OPENGL=0) ;;
  gl)   core=mednafen_psx_hw; args=(HAVE_OPENGL=1) ;;
  *) echo "variant: soft or gl" >&2; exit 2 ;;
esac

tree="$work/$variant"
rm -rf "$tree"
mkdir -p "$tree" "$out"
tar -xzf "$archive" -C "$tree" --strip-components=1 --no-same-owner

if [ "$variant" = gl ]; then
  python3 -I - "$tree/rhi/rhi_lib_gl.c" <<'PY'
import sys
path = sys.argv[1]
text = open(path, encoding='utf-8', newline='').read()
anchor = 'renderer->fb_feedback_texture.id ? renderer->internal_upscaling : 0);\n'
first = text.find(anchor)
if first < 0 or text.find(anchor, first + 1) >= 0:
    raise SystemExit('the place to clear texture unit 1 is not where the trial found it')
at = first + len(anchor)
clear = ('      /* Unit 1 may still hold fb_out, the draw target, when no HD texture\n'
         '       * is in use; WebGL refuses a draw whose program samples a unit\n'
         '       * holding a texture of the draw framebuffer. */\n'
         '      glActiveTexture(GL_TEXTURE1);\n'
         '      glBindTexture(GL_TEXTURE_2D, 0);\n')
open(path, 'w', encoding='utf-8', newline='').write(text[:at] + clear + text[at:])
PY
fi

lib="lib${core}_libretro.a"
started=$(date +%s)
( cd "$tree" && emmake make platform=emscripten STATIC_LINKING=0 "${args[@]}" \
    GIT_VERSION=" trial" LD="$gather" CC_LINK="$gather" TARGET="$lib" -j8 ) > "$out/$variant-make.log" 2>&1
echo "compile: $(( $(date +%s) - started )) s"

flags=(-O3 -DNDEBUG -DEMSCRIPTEN -msimd128 -fPIC -I"$tree/libretro-common/include" -D__LIBRETRO__)
for file in rthreads/rthreads.c rthreads/retro_eventcount.c queues/retro_spsc.c queues/retro_waitable_spsc.c; do
  emcc -c "${flags[@]}" "$tree/libretro-common/$file" -o "$tree/$(basename "$file" .c).extra.o"
done
emar rs "$tree/$lib" "$tree"/*.extra.o

link_extra=()
if [ "$variant" = gl ]; then
  link_extra=(-DRL_HOST_GPU --js-library "$host/src/rl_gl.js"
              -sUSE_WEBGL2=1 -sMIN_WEBGL_VERSION=2 -sMAX_WEBGL_VERSION=2 -sFULL_ES3=1
              '-sEXPORTED_RUNTIME_METHODS=HEAPU8,HEAP16,UTF8ToString,stringToNewUTF8,FS,specialHTMLTargets,GL')
fi
RL_HOST_DIR="$host" "$cores_repo/tools/build/link_module.sh" "$tree/$lib" "$out/${core}_rl.mjs" "${link_extra[@]}" \
  > "$out/$variant-link.log" 2>&1 || { grep -i error "$out/$variant-link.log" | head -20; exit 1; }
echo "module: $out/${core}_rl.mjs, $(stat -c %s "$out/${core}_rl.wasm") bytes of WebAssembly"
