#!/bin/sh
set -eu
# Linux portability test. Give the absolute Blender executable and a writable external scratch folder.
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
project=$(CDPATH= cd -- "$here/../../../.." && pwd)
scratch=$(mktemp -d "${2:-/tmp}/triact-station-portable.XXXXXXXX")
cp "$here/review/Low-play-workstation.blend" "$scratch/Option.blend"
cp "$here/portable.py" "$scratch/portable.py"
bwrap --setenv TRIACT_HIDDEN_PROJECT "$project" --setenv TMPDIR "$scratch" --ro-bind / / --dev /dev --tmpfs "$project" --bind "$scratch" "$scratch" --chdir "$scratch" \
    "$1" -b "$scratch/Option.blend" --python-exit-code 1 -P "$scratch/portable.py"
cp "$scratch/Portable-open.json" "$here/review/Portable-open.json"
