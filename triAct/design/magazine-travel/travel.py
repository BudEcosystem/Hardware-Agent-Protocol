"""Prepare the selected empty shelf in the real R4 scene and run its continuous transfer checks."""

from pathlib import Path
import argparse
import hashlib
import json
import sys

import bpy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import slide_path  # noqa: E402
import transfer_clearance  # noqa: E402

SCENE = "02 · Installed workstation"
LIFT = "Magazine Z indexing carriage"
GATE = "Cassette • retaining comb"
PITCH = 7.5


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def select_slot(slot):
    if slot not in range(1, 7):
        raise ValueError("Choose slot 1 through 6")
    sc = bpy.data.scenes[SCENE]
    bpy.context.window.scene = sc
    sc.frame_set(1)
    lift = bpy.data.objects[LIFT]
    if abs(lift.location.z) > 1e-5:
        raise ValueError("Start from the saved slot 04 working datum")
    offset = (4 - slot) * PITCH
    moved = []
    if slot != 4:
        local_z = 156 - offset
        # Keep a genuinely full set of neighbours: place the selected shelf's former
        # reference slide, frosted field and its four bars on the vacant shelf 04.
        for obj in lift.children:
            if (
                obj.name.startswith(("Stored slide ", "Frosted label field", "Label • scan bars"))
                and 0 <= obj.location.z - local_z < 0.7
            ):
                obj.location.z += offset
                moved.append(obj)
        if len(moved) != 6:
            raise ValueError(f"Expected six loaded-neighbour parts; found {len(moved)}")
        for obj in lift.children:
            if obj.get("shelf_number") == slot:
                obj.location.z += offset
                moved.append(obj)
    lift.location.z = offset
    bpy.context.view_layer.update()
    return sc, offset, moved


def transfer(slot):
    scene, offset, moved = select_slot(slot)
    glass = slide_path.check()
    mechanism = transfer_clearance.screen(scene)
    return {
        "slot": slot,
        "lift_z_mm": offset,
        "pass": not (glass["envelope_intrusions"] or mechanism["intrusions"]),
        "source_sha256": sha(bpy.data.filepath),
        "selected_center_mm": [-80, -144, 156],
        "relocated_neighbour_geometry": [o.name for o in moved],
        "occupied_other_slots": [i for i in range(1, 7) if i != slot],
        "payload_intervals": glass["motion_intervals"],
        "installed_obstacle_count": glass["installed_obstacle_instances"],
        "carriage_intervals": mechanism["quarter_frame_swept_intervals"],
        "carriage_pairs": mechanism["tested_pairs"],
        "carriage_components": mechanism["moving_parts"],
        "tolerance_mm": mechanism["tolerance_mm"],
        "payload_hits": glass["envelope_intrusions"],
        "carriage_hits": mechanism["intrusions"],
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--slot", type=int, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    report = transfer(args.slot)
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(
        "TRANSFER",
        args.slot,
        report["pass"],
        report["payload_hits"],
        report["carriage_hits"],
        flush=True,
    )
