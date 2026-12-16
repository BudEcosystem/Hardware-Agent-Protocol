"""First-article receiving limits for the complete cartridge and documented guard assumptions."""

from pathlib import Path
import hashlib
import json

P = Path(__file__).resolve().parent


def write():
    r = P / "review"
    n = r / "Clutch-reader.blend"
    d = json.loads((r / "installed.json").read_text())
    head_floor = 0.44
    # Drawing tolerances and molding burr are deducted even when adverse in opposite senses.
    slot_floor = 14.86 - (14 + head_floor) - 0.14 - 0.15 - 0.070 - 0.020
    side = (1.10 - (0.340 + 0.015)) / 2 - 0.15 - 0.105
    assert side > 0.11 and slot_floor > 0.0399
    wall_thread = min(2.2, 2.21)
    out = {
        "native_sha256": d["native_sha256"],
        "drawing": "Sharp GP1S396HCPSF OP13020EN p.2",
        "varied_dimensions_mm": {
            "slot_min_width": 1.10,
            "slot_max_burr_each_side": 0.15,
            "max_vane_thickness": 0.355,
            "allow_combined_lateral_offset_including_installed_head_and_fork_motion": 0.105,
            "slot_floor_nominal_above_package_base": 0.44,
            "slot_floor_increase_from_body_height_and_slot_depth": 0.14,
            "slot_floor_burr": 0.15,
            "max_fitted_normal_position_error_including_solder_standoff": 0.070,
            "vane_small_X_edge_tolerance": 0.020,
            "vane_small_X_nominal": 14.86,
        },
        "nominal_slot_side_clearance_each_mm": 0.43,
        "adverse_slot_side_clearance_each_mm": side,
        "nominal_slot_root_clearance_mm": 0.42,
        "adverse_slot_root_clearance_mm": slot_floor,
        "install_threads": {
            "M1_6_pitch_mm": 0.35,
            "head_screw_length_mm": 3.0,
            "head_FR4_thickness_mm": 0.80,
            "head_nominal_thread_overlap_mm": 2.20,
            "deck_screw_length_mm": 4.0,
            "deck_nominal_thread_overlap_mm": 2.21,
            "minimum_after_one_pitch_runout_each_end_and_0_10mm_allowance_mm": wall_thread
            - 0.70
            - 0.10,
        },
        "requirements": [
            "Inspect true package face to cured soldered head position, side centering and loaded fork play against the allocated combined limits.",
            "The slit height and slit position in parentheses are reference dimensions. Scan raw light at all actual endpoints, edges, temperatures and azimuths. Refuse out-of-band parts or assemblies.",
            "For powered operation show at least 0.260 mm measured full-depth dog overlap throughout the actual qualified ENG window, or a stronger project-specific limit demonstrated on a torque fixture.",
        ],
        "qualification": "Mechanical/optical prototype model; no receiving or endurance measurement was performed.",
    }
    assert hashlib.sha256(n.read_bytes()).hexdigest() == d["native_sha256"]
    (r / "receiving.json").write_text(json.dumps(out, indent=2) + "\n")


if __name__ == "__main__":
    write()
