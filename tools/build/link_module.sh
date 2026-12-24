#!/usr/bin/env bash
# Links one compiled core with the host into a WebAssembly module.
#
# usage: link_module.sh <core archive (.a)> <output (.mjs)> [--gpu] [extra emcc arguments]
#
# The host is the small layer in the libretrolab repository that answers the
# core in libretro's terms; its location comes from RL_HOST_DIR (default:
# ../libretrolab/host beside this repository). The module exports the rl_*
# functions and nothing of the core's own.
#
# --gpu is for a core that draws with the graphics card: it links the host's
# WebGL 2 side (OpenGL ES 3.0 for the core), and the module exports what a
# page needs to give it a canvas.
set -euo pipefail

archive="$1"
output="$2"
shift 2

gpu=false
if [ "${1:-}" = "--gpu" ]; then
  gpu=true
  shift
fi

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
host="${RL_HOST_DIR:-$here/../../../libretrolab/host}"

# A module built with threads also exports its pool of workers, so the page
# can end them when the game closes: each game gets a module of its own, and
# a worker left running keeps that module's memory alive. So would the wait
# the page makes for its threads' messages, which the host's rl_threads.js
# does without.
runtime_methods=HEAPU8,HEAP16,UTF8ToString,stringToNewUTF8,FS
thread_arguments=()
for argument in "$@"; do
  if [ "$argument" = "-pthread" ]; then
    runtime_methods="$runtime_methods,PThread"
    thread_arguments=(--js-library "$host/src/rl_threads.js")
  fi
done

gpu_arguments=()
if [ "$gpu" = true ]; then
  runtime_methods="$runtime_methods,specialHTMLTargets,GL"
  gpu_arguments=(-DRL_HOST_GPU --js-library "$host/src/rl_gl.js"
    -sUSE_WEBGL2=1 -sMIN_WEBGL_VERSION=2 -sMAX_WEBGL_VERSION=2 -sFULL_ES3=1)
fi

emcc -O3 \
  "$host/src/rl_host.c" "$archive" \
  -I"$host/include" -I"$host/src" \
  -Wall -Wextra -Wno-unused-parameter \
  --no-entry \
  -sMODULARIZE=1 -sEXPORT_ES6=1 -sEXPORT_NAME=createCore \
  -sENVIRONMENT=web,worker,node \
  -sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=33554432 -sSTACK_SIZE=1048576 \
  -sEXPORTED_RUNTIME_METHODS="$runtime_methods" \
  -sEXPORTED_FUNCTIONS=_malloc,_free \
  -sFILESYSTEM=1 \
  ${gpu_arguments[@]+"${gpu_arguments[@]}"} \
  ${thread_arguments[@]+"${thread_arguments[@]}"} \
  "$@" \
  -o "$output"
