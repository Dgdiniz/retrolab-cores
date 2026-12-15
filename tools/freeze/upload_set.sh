#!/usr/bin/env bash
# Uploads a set of copied packages, their source archives and their records
# to an R2 bucket, under one prefix.
#
# usage: upload_set.sh <set directory> <bucket> <prefix> <channel> [<channel> ...]
#
# Run it from a folder where `npx wrangler` resolves and is logged in. A
# package or a source archive is uploaded as immutable: a name under the
# prefix is written once and never again. The two records can be corrected,
# so they are cached for an hour only.
set -euo pipefail

set_dir="$1"; bucket="$2"; prefix="$3"
shift 3

put() { # <key> <file> <content type> <cache control>
  npx wrangler r2 object put "$bucket/$prefix/$1" --file="$2" \
    --content-type "$3" --cache-control "$4" --remote >/dev/null 2>&1 \
    && echo "ok   $prefix/$1" || { echo "FAIL $prefix/$1"; return 1; }
}

immutable='public, max-age=31536000, immutable'
for channel in "$@"; do
  for file in "$set_dir/$channel"/*; do
    [ -f "$file" ] || continue
    put "$(basename "$file")" "$file" application/octet-stream "$immutable"
  done
done
for file in "$set_dir"/sources/*.tar.gz; do
  put "sources/$(basename "$file")" "$file" application/gzip "$immutable"
done
put packages.json "$set_dir/packages.json" application/json 'public, max-age=3600'
put sources.json "$set_dir/sources/sources.json" application/json 'public, max-age=3600'
echo "done"
