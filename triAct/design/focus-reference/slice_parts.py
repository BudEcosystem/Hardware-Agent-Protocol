"""Slice the six focus fixture STLs as supplied and retain a hash for each."""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "magazine-travel"))
from slice_check import inspect  # noqa:E402

ap = argparse.ArgumentParser()
ap.add_argument("--slicer", default="prusa-slicer")
ap.add_argument("--dir", type=Path, default=HERE / "review")
args = ap.parse_args()
profiles = {
    "fixed-left-jaw": (0.40, 0.15, False),
    "fixed-right-frame": (0.40, 0.15, True),
    "stage-clamp-cams": (0.40, 0.15, True),
    "opaque-blade-gauge": (0.25, 0.10, False),
    "liner-gauge": (0.40, 0.10, False),
    "pressure-pad": (0.40, 0.15, False),
}
r = [
    inspect(args.slicer, args.dir / (name + ".stl"), *settings)
    for name, settings in profiles.items()
]
(args.dir / "slice.json").write_text(
    json.dumps(dict(units="mm", parts=r, physical_print=False), indent=2) + "\n"
)
