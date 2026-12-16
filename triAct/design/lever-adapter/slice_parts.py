"""Slice each removable adapter member in its provided orientation."""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "magazine-travel"))
from slice_check import inspect

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--slicer", default="prusa-slicer")
args = p.parse_args()
items = [
    inspect(args.slicer, file, 0.4, 0.15, True)
    for file in sorted((HERE / "review").glob("*.stl"))
]
if len(items) != 5:
    raise ValueError("Expected the frame, pressure jaw, carriage, pinion and fork")
(HERE / "review/slice.json").write_text(
    json.dumps(dict(parts=items, physical_print=False), indent=2) + "\n"
)
