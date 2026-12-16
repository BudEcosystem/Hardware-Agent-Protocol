#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$DIR/../../.." && pwd)"
export PYTHONPATH="$REPO/sdk/python/src${PYTHONPATH:+:$PYTHONPATH}"
exec "$DIR/.venv/bin/python" "$DIR/run_guardian.py" "$@"
