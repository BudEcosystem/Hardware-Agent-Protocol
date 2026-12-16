"""Verify upright fixed frame and side-oriented island clamp on every slicer layer."""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "magazine-travel"))
from slice_check import inspect  # noqa: E402

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--slicer", default="prusa-slicer")
args = p.parse_args()
parts = [
    inspect(args.slicer, HERE / "review" / (name + ".stl"), nozzle, layer, True)
    for name, nozzle, layer in (
        ("fixed-right-park-frame", 0.4, 0.15),
        ("stage-park-cams", 0.25, 0.10),
    )
]
(HERE / "review/slice.json").write_text(
    json.dumps(dict(parts=parts, physical_print=False), indent=2) + "\n"
)
