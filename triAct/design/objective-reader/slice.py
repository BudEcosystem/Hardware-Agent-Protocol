"""Slice the actual millimetre fit parts with a native PrusaSlicer executable."""

import argparse, sys, json
from pathlib import Path

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P.parent / "magazine-travel"))
from slice_check import inspect

p = argparse.ArgumentParser()
p.add_argument("slicer")
a = p.parse_args()
items = []
for stl in sorted((P / "print").glob("*.stl")):
    items.append(inspect(a.slicer, stl, 0.25, 0.10, stl.stem != "spring-cover"))
(P / "review/slices.json").write_text(json.dumps(items, indent=2) + "\n")
print([(x["stl"], x["layers"]) for x in items])
