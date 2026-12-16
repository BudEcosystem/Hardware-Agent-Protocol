"""Independently check manufacturing artifacts, scanner admission, microscope pixels and failure receipts."""

from hashlib import sha256
import json
import numpy as np
from PIL import Image
import trimesh

from assembly_scan.scan_motion.carriage_camera_audit import inference_trace, microscope
from joint_mount_guide_enrollment import DEST, check_installed
from joint_mount_guide_study import OUT
from motion_replay import verify
from optics import analyze


def read(file):
    return json.loads(file.read_bytes())


def ring(folder, soft):
    r = read(folder / "result.json")
    g = read(folder / "guide-observations.json")
    assert r["passed"] and inference_trace(r["trace"], r["model"])
    assert (
        all(m["lease"] for m in r["arm_moves"])
        and g["other_clearance_mm_capped_at_5"] >= 2
    )
    assert g["contacts"] and all(c["admitted"] for c in g["contacts"][:-1])
    assert (
        read(folder / "fixture.json")["guide_step"]
        == sha256((OUT / "guided-station.step").read_bytes()).hexdigest()
    )
    still = [f for c in r["calls"] if c["name"] == "stream_frames" for f in c["result"]]
    moving = [s["frame"] for b in r["motion_bursts"] for s in b["observations"]]
    assert len({v["frame_id"] for v in still + moving}) == len(still) + len(moving)
    for f in still:
        p = folder / "frames" / (f["frame_id"] + ".png")
        with Image.open(p) as im:
            recovered = analyze(np.asarray(im, dtype=np.uint16))
        assert sha256(p.read_bytes()).hexdigest() == f["sha256"] and all(
            f[k] == v for k, v in recovered.items()
        )
    assert verify(folder, r) == read(folder / "replay.json")
    assert r["answer"]["frame_id"] == still[-1]["frame_id"]
    if soft:
        last = r["arm_moves"][-1]
        assert (
            last["phase"] == "insert focus"
            and last["state"] == "failed"
            and not last["error"]["mayHaveActed"]
        )
        assert (
            r["trace"][-1]["action"] == "hold"
            and r["answer"]["outcome"] == "unresolved"
            and not g["contacts"][-1]["admitted"]
        )
        assert all(m["state"] == "completed" for m in r["arm_moves"][:-1])
        assert r["final_dials"]["focus"] == 0 and not any(
            b["knob"] == "focus" for b in r["motion_bursts"]
        )
    else:
        assert all(m["state"] == "completed" for m in r["arm_moves"]) and all(
            c["admitted"] for c in g["contacts"]
        )
        assert {b["knob"] for b in r["motion_bursts"]} == {
            "focus",
            "light",
            "stage_x",
            "stage_y",
        } and r["answer"]["outcome"] == "done"
    return dict(
        model=r["model"],
        decisions=len(r["trace"]),
        outcome=r["answer"]["outcome"],
        leased_operations=len(r["arm_moves"]),
        still_images=len(still),
        moving_images=len(moving),
        worst_mm=max(c["max_lateral_mm"] for c in g["contacts"]),
        other_clearance_mm_capped_at_5=g["other_clearance_mm_capped_at_5"],
    )


def run():
    paths = read(OUT / "enrolled-motion.json")
    assert len(paths) == 122 and all(r["aligned"] for r in paths)
    assert sum(r["samples"] for r in paths) == 205485 and len(
        {r["operation"] for r in paths}
    ) == len(paths)
    tol = read(OUT / "combined-tolerances.json")
    checks = read(OUT / "loaded-step.json")
    assert (
        len(checks) == 101
        and min(d["arbor_gap_mm"] for r in checks for d in r["end_float"]) > 0.18
    )
    assert max(r["guide_overlap_mm3"] for r in checks) < 1e-5
    stiffness = read(OUT / "yoke-stiffness.json")
    assert (
        stiffness["step_sha256"] == sha256((OUT / "yoke.step").read_bytes()).hexdigest()
    )
    cad = read(OUT / "cad-check.json")
    mesh_check = {}
    for n in ("liner", "yoke"):
        tri = trimesh.load(OUT / (n + "-fit.stl"), force="mesh")
        assert tri.is_volume and abs(tri.volume / cad[n + "_volume_mm3"] - 1) < 0.005
        mesh_check[n] = dict(watertight=tri.is_watertight, volume_mm3=tri.volume)
    assert cad["solids"] == read(OUT / "blender-readback.json")["meshes"] == 14
    hp = read(OUT / "directions-and-faults.json")
    result = dict(
        operations=len(paths),
        states=sum(r["samples"] for r in paths),
        max_lateral_mm=max(r["max_lateral_mm"] for r in paths),
        motor_peak_nm=np.max([r["motor_peak_nm"] for r in paths], axis=0).tolist(),
        max_drag_nm=max(r["peak_drag_nm"] for r in paths),
        loaded_cad_placements=len(checks),
        minimum_arbor_gap_mm=min(
            d["arbor_gap_mm"] for r in checks for d in r["end_float"]
        ),
        stl_checks=mesh_check,
        minimum_body_stiffness_n_mm=stiffness["meshes"][-1]["minimum_k_n_per_mm"],
        directional_strokes=len(hp["directions"]),
        combined_states=sum(d["samples"] for d in tol["rows"]),
        combined_max_lateral_mm={
            k: max(r["max_lateral_mm"] for r in tol["rows"] if r["k_n_mm"] == k)
            for k in (50, 100)
        },
        reference=ring(OUT / "live-reference", False),
        soft=ring(OUT / "live-soft", True),
    )
    scan = read(DEST / "readback.json")
    batch = DEST / "acquisition"
    assert check_installed(batch) == scan["guide_solids"] == 32
    pin = (DEST / "enrollment-pin.txt").read_text().strip()
    assert (
        scan["enrollment"] == pin
        and scan["guide_step_sha256"]
        == sha256((OUT / "guided-station.step").read_bytes()).hexdigest()
    )
    stations = read(batch / "fixture.json")["stations"]
    beadfolder = OUT / "signed-bead"
    result["signed_bead"] = microscope(beadfolder, pin, stations, recorded=True)
    assert read(beadfolder / "fixture.json")["guided_scanner_enrollment"] == pin
    assert all(
        c["admitted"] for c in read(beadfolder / "guide-observations.json")["contacts"]
    )
    result["scanner"] = dict(
        guide_solids=32,
        images=scan["accepted_images"],
        sites=scan["executed_sites"],
        clearance=scan["clearance"],
        park_us=scan["park_us"],
    )
    (OUT / "acceptance.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    run()
