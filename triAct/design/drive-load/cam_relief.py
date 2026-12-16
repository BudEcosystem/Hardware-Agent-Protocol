"""Ray-test a virtual alternate shoulder against the original reader optics and spring."""

import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
READER = HERE.parent / "objective-reader"


def replace_outline(optics, name):
    body = bpy.data.objects[name + " | registered lower cam"]
    to_local = optics.inv @ body.matrix_world
    vertices = [to_local @ v.co for v in body.data.vertices]
    changed = 0
    largest = 0.0
    for v in vertices:
        radius = math.hypot(v.x, v.y)
        azimuth = math.degrees(math.atan2(v.x, -v.y))
        local = abs((azimuth - optics.PHASE[name] + 180) % 360 - 180)
        if not 8 < local < 22 or abs(radius - optics.cam(local)) > 0.025:
            continue
        new_radius = optics.CREST - (local - 8) * (optics.CREST - 38.05) / 14
        cut = max(0.0, radius - new_radius)
        v.x *= (radius - cut) / radius
        v.y *= (radius - cut) / radius
        changed += 1
        largest = max(largest, cut)
    if changed == 0 or largest < 2.4:
        raise ValueError(f"No complete shoulder located on {name}")
    optics.cams[name] = BVHTree.FromPolygons(
        vertices, [list(f.vertices) for f in body.data.polygons]
    )
    return {"vertices": changed, "max_radial_removal_mm": largest}


def main():
    source = READER / "optics.py"
    with TemporaryDirectory() as tmp:
        # The released optical verifier evaluates the loaded workstation on import.
        # Redirect its output, then rerun the same verifier against three virtual meshes.
        sys.argv = [sys.argv[0], "--", tmp]
        spec = importlib.util.spec_from_file_location("reader_optics", source)
        optics = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(optics)
        receipt = Path(tmp) / "optical-sweep.json"
        original = json.loads(receipt.read_text())
        cuts = {name: replace_outline(optics, name) for name in optics.OPEN}
        optics.main()
        alternative = json.loads(receipt.read_text())
    release = json.loads((READER / "review/optical-sweep.json").read_text())
    compare = (
        "blend_sha256",
        "poses",
        "sweep_deg",
        "accepted_window_deg",
        "wide_bound_deg",
        "wide_unknown_bit_false_station",
        "false_identity_count",
        "missing_accepted_count",
        "depth_offset_faults",
        "pass",
    )
    for key in compare:
        if original[key] != release[key] or alternative[key] != original[key]:
            raise AssertionError(
                f"Different released or candidate optical result at {key}"
            )
    peak = "peak_ideal_cam_torque_N_mm"
    if not (
        alternative["pass"]
        and 0 < alternative["spring"][peak] < original["spring"][peak] - 4
    ):
        raise AssertionError("Expected repeatable reduction in peak spring torque")
    report = {
        "study": "Virtual outer-shoulder relief; saved workstation and production parts unchanged",
        "optics_source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "cuts": cuts,
        "original": original["spring"],
        "candidate": alternative["spring"],
        "retained_optical_checks": {k: alternative[k] for k in compare},
        "method": "Full mesh ray scan, same spring, 0.05 degree differenced follower displacement; no friction, inertia or OEM detent.",
    }
    (HERE / "review/cam-relief.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
