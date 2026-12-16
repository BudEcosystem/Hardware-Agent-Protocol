"""Check manifold geometry and extrusion on every layer of the two new print files."""

import argparse
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "magazine_slice", ROOT.parent / "magazine-travel/slice_check.py"
)
slicer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(slicer)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slicer", default="prusa-slicer")
    args = parser.parse_args()
    parts = []
    for name, qty, support, material in [
        ("sensor-hanger-with-loom-rest", 1, True, "rigid polymer fit-trial"),
        ("soft-stack-rest-print-five", 5, False, "compliant TPU fit-trial"),
    ]:
        result = slicer.inspect(
            args.slicer, ROOT / "print" / (name + ".stl"), 0.25, 0.10, support
        )
        parts.append({**result, "fitted_quantity": qty, "planned_material": material})
    report = {
        "parts": parts,
        "scope": "Mesh and toolpath evidence. Finishing, resilience, dimensional control, solder-pocket depth and groove fit require physical trials.",
    }
    (ROOT / "review/print.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
