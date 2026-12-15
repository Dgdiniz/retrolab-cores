#!/usr/bin/env bash
# Stands where a core's makefile would call the linker, and only gathers the
# object files into a static library.
#
# A core is linked later, with the host, by link_module.sh. Its makefile,
# asked for the stand-alone form of the core, ends with a link command of its
# own, and makefiles differ in which variable names the linker (LD, CC_LINK,
# CXX) and in how they pass the output. This script takes whatever link
# command line it is given, finds the output and the object files in it, and
# archives them. Every other argument (libraries, flags) is dropped: the
# final link decides those.
#
# usage, from a makefile:  <this script> ... -o <output> ... <objects> ...
set -euo pipefail

out=""
objects=()
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="${2:-}"; shift 2 ;;
    -o?*) out="${1#-o}"; shift ;;
    *.o) objects+=("$1"); shift ;;
    *) shift ;;
  esac
done

[ -n "$out" ] || { echo "gather_objects: the link command names no output (-o)" >&2; exit 2; }
[ "${#objects[@]}" -gt 0 ] || { echo "gather_objects: the link command names no object file" >&2; exit 2; }

rm -f "$out"
exec emar rcs "$out" "${objects[@]}"
