#!/bin/sh
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
project=$(CDPATH= cd -- "$here/../../.." && pwd)
scratch=$(mktemp -d "${TMPDIR:-/tmp}/triact-link-portable.XXXXXXXX")
cp "$here/review/Linked-workstation.blend" "$scratch/Workstation.blend"
cp "$here/portable.py" "$scratch/check.py"
bwrap --setenv TRIACT_HIDDEN_PROJECT "$project" --setenv TMPDIR "$scratch" --ro-bind / / --dev /dev --tmpfs "$project" --bind "$scratch" "$scratch" --chdir "$scratch" \
    "$1" -b "$scratch/Workstation.blend" -t 3 --python-exit-code 1 -P "$scratch/check.py"
cp "$scratch/Portable-open.json" "$here/review/Portable-open.json"
