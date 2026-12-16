"""Verify the corrected hardware enrollment, motion receipts and saved optical benchmark."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image

from assembly_scan.reader import Commissioning
from kit import Layout, ROOT
from optics import analyze
from motion_replay import verify
from rack_bead_focus import replay
from seam_service_trial import assess


def read(f):
    return json.loads(f.read_bytes())


def audit(folder):
    layout = Layout.read(folder / "layout.json")
    records = {}
    cad = read(folder / "fit.json")
    whole = read(folder / "structure-readback.json")
    if (
        cad["layout"] != layout.identity
        or cad["assembly_step_sha256"]
        != hashlib.sha256((folder / "structure.step").read_bytes()).hexdigest()
    ):
        raise ValueError("fabrication record differs from assembly")
    if not assess(
        read(folder / "service.json"), layout, layout.identity, [0] * layout.axes, []
    )["proceed"]:
        raise ValueError("intermodule screw access unverified")
    if (
        whole["solids"] != cad["structure_solids"]
        or whole["material_overlap_mm3"] > 1e-4
        or whole["verified_thread_engagements"] != 4 * (len(layout.modules) - 1)
        or max(whole["rotor_overlap_mm3"]) > 1e-4
    ):
        raise ValueError("incomplete assembly readback")
    for label in ("holdout", "recorded-bead"):
        root = folder / label
        r = read(root / "result.json")
        e = r["installation_evidence"]
        scan = root / "assembly-scan"
        guard = Commissioning(
            layout,
            scan / "initial",
            scan / "service-contact",
            scan / "installation.json",
        )
        guard.require()
        if (
            not r["passed"]
            or r["assembly"] != layout.identity
            or e["assembly"] != layout.identity
            or e["scan_sha256"] != guard.receipt["scan_sha256"]
            or not e["admitted"]
            or not all(m["state"] == "completed" and m["lease"] for m in r["arm_moves"])
            or not r["trace"]
            or not all(
                t["reply"]["done"] and t["reply"]["model"] == r["model"]
                for t in r["trace"]
            )
            or {burst["knob"] for burst in r["motion_bursts"]}
            != {"stage_x", "stage_y", "focus", "light"}
        ):
            raise ValueError("incomplete microscope evidence " + label)
        bursts = [
            f
            for c in r["calls"]
            if c["name"] == "stream_frames" and isinstance(c["result"], list)
            for f in c["result"]
        ]
        moving = [o["frame"] for b in r["motion_bursts"] for o in b["observations"]]
        if len({v["frame_id"] for v in bursts + moving}) != len(bursts + moving):
            raise ValueError("duplicate exposure")
        if label == "holdout":
            optical = verify(root, r)
            for f in bursts:
                path = root / "frames" / (f["frame_id"] + ".png")
                with Image.open(path) as im:
                    stats = analyze(np.array(im, dtype=np.uint16))
                if hashlib.sha256(path.read_bytes()).hexdigest() != f["sha256"] or any(
                    f[k] != v for k, v in stats.items()
                ):
                    raise ValueError("stored ring exposure differs")
            reference = read(ROOT / "workcell/dataset/truth.json")["holdout"][
                "best_focus_um"
            ]
            err = abs(20 + r["final_dials"]["focus"] * 100 / 360 - reference)
            if err > 0.75:
                raise ValueError("holdout focus outside tolerance")
            accuracy = dict(axial_focus_error_um=err)
        else:
            optical = replay(root, r)
            if r["transmission"]["shafts"]["drag_scale"] != 4:
                raise ValueError("incorrect shaft drag")
            accuracy = dict(
                bead_error_um=r["specimen_check"]["error_um"],
                max_image_rms_dn=optical["max_rms_dn"],
            )
        if optical != read(root / "replay.json"):
            raise ValueError("microscope replay differs")
        records[label] = dict(
            model=r["model"],
            decisions=len(r["trace"]),
            leased_moves=len(r["arm_moves"]),
            stationary_images=len(bursts),
            moving_images=len(moving),
            screened_states=r["screened_states"],
            **accuracy,
        )
    stale = read(folder / "legacy-enrollment/result.json")
    (move,) = stale["arm_moves"]
    if (
        not stale["passed"]
        or stale["decision"] != "hold"
        or not move["lease"]
        or move["effect"] != "none"
        or stale["before"]["value"] != stale["after"]["value"]
        or stale["initial_dials"] != stale["final_dials"]
    ):
        raise ValueError("legacy mount enrollment allowed motion")
    optics = read(folder / "scanner-route/readback.json")
    route = read(folder / "scanner-route/screen.json")
    if (
        optics["assembly"] != layout.identity
        or route["assembly"] != layout.identity
        or optics["replayed_native_frames"] != 212
        or route["complete_stations"] != 40
        or route["failures"]
        or optics["failed_shutters"]
        or not optics["changed_images_against_historical_build"]
        or min(route["clearance"][key] for key in ("external_bound_mm", "arm_bound_mm"))
        < 3
    ):
        raise ValueError("previous scanner route does not cover revised CAD")
    result = dict(
        route_replay=optics,
        mount=layout.joint_mount,
        assembly=layout.identity,
        structural_pieces=cad["bom_parts"],
        cad_solids=whole["solids"],
        legacy_washer_clash_mm3=cad["legacy_interferences"][0]["washer_overlap_mm3"],
        legacy_screw_clash_mm3=cad["legacy_interferences"][0]["screw_overlap_mm3"],
        min_thread_tip_recess_mm=cad["min_tip_recess_mm"],
        service_stations=whole["verified_thread_engagements"],
        microscope=records,
        legacy_enrollment_challenge=stale["installation_evidence"],
    )
    (folder / "acceptance.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    audit(p.parse_args().folder)
