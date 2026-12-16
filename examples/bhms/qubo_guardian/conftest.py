"""Resolve the example environment and local BHMS SDK before collecting Guardian tests."""

import sys
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _THIS_DIR.parents[2]
for _p in list(sys.path):
    if ".venv" in _p and "site-packages" in _p:
        sys.path.remove(_p)
        sys.path.insert(0, _p)
        break
for _extra in (str(_REPO_ROOT / "sdk/python/src"), str(_THIS_DIR)):
    if _extra not in sys.path:
        sys.path.insert(0, _extra)
