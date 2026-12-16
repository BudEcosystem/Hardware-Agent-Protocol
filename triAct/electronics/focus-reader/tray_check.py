"""Check the exported KiCad underside envelopes and slice the supplied reader tray."""

import argparse
import hashlib
import importlib.util
import json
import math
from pathlib import Path


HERE = Path(__file__).resolve().parent
REVIEW = HERE / "review"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def nearest_fixed(parts, obstacle):
    """Bound each package courtyard against every circular obstacle on its face."""
    gaps = []
    for ref, part in parts.items():
        if not part["bcu"]:
            continue
        (left, top), (right, bottom) = part["bbox"]
        for name, fixed in parts.items():
            if fixed["bcu"] or name.startswith("H") != (obstacle == "boss"):
                continue
            for number, x, y, hole in fixed["pads"]:
                if not hole:
                    continue
                # Oversize solder/lead envelope includes a 2.10 mm solder-fillet diameter.
                radius = 3.25 if obstacle == "boss" else 1.05
                dx = max(0, left - x, x - right)
                dy = max(0, top - y, y - bottom)
                gap = math.hypot(dx, dy) - radius
                gaps.append((gap, ref, name, number))
    gap, ref, name, number = min(gaps)
    if gap <= 0:
        raise ValueError(f"Underside footprint {ref} hits {name} {number}")
    return dict(comparisons=len(gaps), bound_mm=round(gap, 4), component=ref,
                obstacle=name, pad=number)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slicer", default="prusa-slicer")
    args = parser.parse_args()
    shape = json.loads((REVIEW / "tray-fit.json").read_text())
    data = json.loads((REVIEW / "board-datums.json").read_text())
    board = HERE / "focus-reader.kicad_pcb"
    stl = REVIEW / "reader-tray.stl"
    assert sha(board) == shape["board_sha256"] == data["sha256"]
    assert sha(stl) == shape["stl_sha256"]
    assert sha(REVIEW / "Focus-reader.blend") == shape["blend_sha256"]
    clearance = shape["board_floor_clearance_mm"]
    lead_projection = shape["THT_tail_allowance_mm"]
    # XAL4040 package maximum height used by the populated Blender model.
    assert math.isclose(clearance - 4.10, shape["bottom_inductor_to_tray_floor_mm"])
    assert clearance > lead_projection
    spec = importlib.util.spec_from_file_location(
        "triact_slice", HERE.parents[1] / "design/magazine-travel/slice_check.py"
    )
    slicer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(slicer)
    report = {
        "board_sha256": sha(board),
        "underside_components": sum(p["bcu"] for p in data["parts"].values()),
        "solder_fillet_envelope_diameter_mm": 2.10,
        "B_component_to_THT_fillet": nearest_fixed(data["parts"], "lead"),
        "B_component_to_tray_boss": nearest_fixed(data["parts"], "boss"),
        "maximum_tail_projection_mm": lead_projection,
        "tail_to_floor_bound_mm": clearance - lead_projection,
        "lowest_component_to_floor_mm": shape["bottom_inductor_to_tray_floor_mm"],
        "slice": slicer.inspect(args.slicer, stl, 0.4, 0.2, False),
        "scope": "Nominal layout envelope. Inspect solder fillets, trim lengths, hole gauge, connector seating and printed boss fits on the assembled sample."
    }
    (REVIEW / "tray-check.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
