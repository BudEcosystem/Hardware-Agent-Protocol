"""Check physical shield insertion relative to both actual head tops and slot floors."""

import hashlib
import itertools
import json
from pathlib import Path
import sys

import numpy as np

P = Path(__file__).resolve().parent
R = P / "review"


def common_finished_window(tops):
    # Full .880-.910 fitted range includes load/temperature, metrology and finish.
    return max(14.595, max(tops) - 0.910), min(14.815, min(tops) - 0.880)


def run(scratch):
    mesh = np.load(scratch / "core.npz")
    v = {str(n): mesh["v" + str(i)] for i, n in enumerate(mesh["names"])}
    fork = v["Spindle | 03 Tapped selector fork"]
    blade = fork[(fork[:, 1] > 4.0) & (fork[:, 1] < 4.4) & (fork[:, 2] < 28.61)]
    leading = blade[:, 0].min()
    assert abs(leading - 14.705) < 0.00002
    rows = {}
    for head in ["CR | ENG GP1S396HCPSF", "CR | REL GP1S396HCPSF"]:
        axis = np.unique(v[head][:, 0].round(4))
        assert len(axis) == 3
        base, floor, top = axis
        insertion = float(top - leading)
        gap = float(leading - floor)
        assert abs(insertion - 0.895) < 0.00002 and abs(gap - 0.265) < 0.00002
        rows[head] = {
            "top_mm": float(top),
            "floor_mm": float(floor),
            "blade_front_mm": float(leading),
            "insertion_mm": insertion,
            "floor_clearance_mm": gap,
        }
    admitted = []
    rejected = []
    for a, b in itertools.product((15.52, 15.60, 15.68), repeat=2):
        lo, hi = common_finished_window([a, b])
        item = {"top_X_mm": [a, b], "common_measured_edge_X_window_mm": [lo, hi]}
        (admitted if lo <= hi else rejected).append(item)
    assert len(admitted) == 3 and len(rejected) == 6
    insertion_min = 0.880
    insertion_max = 0.910
    slot_min = 1.16 - 0.06
    burr = 0.15
    catalog_insertion = 0.86
    assert (
        insertion_min - catalog_insertion > 0.0199
        and slot_min - burr - insertion_max > 0.0399
    )
    result = {
        "native_sha256": hashlib.sha256(
            (R / "Clutch-reader-B.blend").read_bytes()
        ).hexdigest(),
        "sharp_sheet": "OP13020EN p2,p7",
        "equivalent_rev_A_nominal_insertion_mm": 15.6 - 14.86,
        "manufacturer_minimum_insertion_mm": catalog_insertion,
        "nominal_measured_meshes": rows,
        "qualified_as_installed_insertion_at_both_heads_mm": [
            insertion_min,
            insertion_max,
        ],
        "minimum_reserve_above_manufacturer_insertion_mm": insertion_min
        - catalog_insertion,
        "catalog_minimum_clean_slot_depth_mm": slot_min,
        "maximum_floor_burr_mm": burr,
        "minimum_worst_floor_clearance_mm": slot_min - burr - insertion_max,
        "admitted_common_mode_corner_examples": admitted,
        "rejected_differential_top_height_examples": rejected,
        "receipt_rule": "Both fully occupied head tops, local slot floor and signed load/heat/finish/measurement bounds are measured on the paired article. Subject the finished-edge interval to the actual combined uncertainty, including shifter rock. Reject nonoverlap; even two separately in-spec packages can fail as a pair.",
    }
    (R / "depth.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
