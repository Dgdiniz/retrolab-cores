#!/usr/bin/env bash
# Links one compiled core with the host into a WebAssembly module.
#
# usage: link_module.sh <core archive (.a)> <output (.mjs)> [extra emcc arguments]
#
# The host is the small frontend in the libretrolab repository; its location
# comes from RL_HOST_DIR (default: ../libretrolab/host beside this repository).
# The module exports the rl_* functions and nothing of the core's own.
set -euo pipefail

archive="$1"
output="$2"
shift 2

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
host="${RL_HOST_DIR:-$here/../../../libretrolab/host}"

# A module built with threads also exports its pool of workers, so the page
# can end them when the game closes: each game gets a module of its own, and
# a worker left running keeps that module's memory alive.
runtime_methods=HEAPU8,HEAP16,UTF8ToString,stringToNewUTF8,FS
for argument in "$@"; do
  if [ "$argument" = "-pthread" ]; then runtime_methods="$runtime_methods,PThread"; fi
done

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
  "$@" \
  -o "$output"
