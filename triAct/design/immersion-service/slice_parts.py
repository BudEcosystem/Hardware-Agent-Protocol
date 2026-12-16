"""Check the dry-side polymer parts; no printed component is an approved wetted surface."""

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "magazine-travel"))
from slice_check import inspect  # noqa: E402

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--slicer", default="prusa-slicer")
    args = p.parse_args()
    parts = [
        inspect(args.slicer, path, 0.4, 0.15, True)
        for path in sorted((HERE / "review").glob("*.stl"))
    ]
    assert len(parts) == 4
    (HERE / "review/slice.json").write_text(
        json.dumps(dict(dry_parts_only=True, parts=parts), indent=2) + "\n"
    )
