"""Cross-check release evidence against both registered assemblies and their actual HMS operations."""

from datetime import datetime
from hashlib import sha256
import json

import numpy as np

from motor_harness import BASE, DEST, ROOT, Layout, json_at
from rack_f_install import build

OUT = DEST / "rack-f"


def main():
    layouts = [
        Layout.read(BASE / name)
        for name in (
            "six-axis-360-ace-rack-f.json",
            "six-axis-180-2link-ace-rack-f.json",
        )
    ]
    assert layouts[0].harness == layouts[1].harness == json.loads(json.dumps(build()))
    load = json_at(OUT / "loaded-trial.json")
    assert (
        load["assembly"] == layouts[0].identity
        and abs(np.linalg.norm(load["force_n"]) - 10) < 1e-8
    )
    replay = json_at(OUT / "frame-load.json")
    assert replay["assembly"] == load["assembly"] and replay["passes_3mm"]
    assert replay["operations"] == [
        load[k]["operationId"] for k in ("operation", "return_operation")
    ]
    times = []
    for key, goal in (
        ("operation", load["target_deg"]),
        ("return_operation", load["start_deg"]),
    ):
        op = load[key]
        assert (
            op["state"] == "completed"
            and op["evidence"]["kind"] == "reported"
            and op["leaseId"]
        )
        np.testing.assert_allclose(op["result"], goal, rtol=0, atol=0.1)
        times.append(
            (
                datetime.fromisoformat(op["updatedAt"])
                - datetime.fromisoformat(op["createdAt"])
            ).total_seconds()
        )
    assert max(times) < 30
    runs = {}
    files = [
        OUT / name
        for name in (
            "installation.json",
            "loaded-trial.json",
            "frame-load.json",
            "coupon-window.json",
            "material-stations.json",
            "frame-compliance.json",
            "frame-cad.json",
            "stationary-frame.step",
            "installation.pdf",
            "configured-bom.csv",
        )
    ]
    for layout, task, folder in zip(
        layouts, ("center", "roll"), ("zeiss-live-f", "roll-live-f")
    ):
        directory = ROOT / "workcell/results/motor-harness" / folder
        source = json_at(directory / (task + ".json"))
        metrics = json_at(directory / "replay.json")
        destination = OUT if task == "center" else OUT / "two-link"
        geometry = json_at(destination / f"frame-{task}.json")
        blender = json_at(destination / "blender-readback.json")
        assert (
            source["agent"] == "claude" and source["model_turns"] and metrics["passed"]
        )
        assert (
            layout.identity
            == source["assembly"]
            == geometry["assembly"]
            == blender["assembly"]
        )
        assert (
            geometry["passes_3mm"]
            and blender["stationary_frame_members"] == 39
            and blender["routed_cables"] == 12
        )
        ops = [
            c["operation"]["operationId"]
            for c in source["calls"]
            if c["name"] == ("place_camera_xy" if task == "center" else "index_camera")
            and c.get("operation", {}).get("state") == "completed"
        ]
        if task == "center":
            ops.insert(0, source["dock_operation"]["operationId"])
        assert ops == geometry["operations"]
        runs[task] = dict(
            model=source["model"],
            assembly=layout.identity,
            exposures=source["gige"]["complete_exposures"],
            saved_images=metrics["frames"],
            drive_setpoints=metrics["verified_drive_setpoints"],
            result=metrics["final_center_error_xy_px"]
            if task == "center"
            else metrics["measured_residual_deg"],
            units="px (X,Y)" if task == "center" else "degrees",
            frame_clearance_mm=geometry["extrema"]["lead_to_frame"]["mm"],
        )
        files.extend(
            [
                directory / (task + ".json"),
                directory / "replay.json",
                destination / f"frame-{task}.json",
                destination / "motor-harness.blend",
                destination / "blender-readback.json",
            ]
        )
    stock = json_at(OUT / "coupon-window.json")["stations"]
    assert len(stock) == 8 and all(
        len(s["settings"]) == 15 and s["passes"] for s in stock
    )
    assert all(s["assembly"] in {layout.identity for layout in layouts} for s in stock)
    broad = json_at(OUT / "material-stations.json")
    structure = json_at(OUT / "frame-compliance.json")
    assert structure["assembly"] == broad["assembly"] == load["assembly"]
    assert all(s["nominal_route"]["all_pass"] for s in structure["stations"])
    worst_broad = min(c["min_bend_mm"] for s in broad["stations"] for c in s["cases"])
    cad = json_at(OUT / "frame-cad.json")
    assert cad["connected"] == cad["reopened_solids"] == 39
    restart = json_at(OUT / "cold-start.json")
    parked = json_at(OUT / "parked-load-trial.json")
    assert restart["assembly"] == parked["assembly"] == load["assembly"]
    assert len(restart["stations"]) == 25
    assert parked["force_n"] == load["force_n"]
    assert (
        parked["operation"]["state"]
        == parked["return_operation"]["state"]
        == "completed"
    )
    files.extend([OUT / "cold-start.json", OUT / "parked-load-trial.json"])
    summary = dict(
        intermediate_restart=dict(
            stations=len(restart["stations"]),
            max_shape_difference_mm=max(
                s["max_span_difference_mm"] for s in restart["stations"]
            ),
            parked_operation_ids=[
                parked[k]["operationId"] for k in ("operation", "return_operation")
            ],
        ),
        load=dict(
            duration_seconds=times,
            force_n=load["force_n"],
            states=replay["integrated_states"],
            checks=replay["nominal_harness"]["checks"],
            peak_holding_nm=replay["nominal_harness"]["extrema"][
                "installed_holding_nm"
            ]["value"],
        ),
        optical=runs,
        broader_grid_passes_bend=bool(worst_broad >= 100),
        broader_grid_minimum_bend_mm=worst_broad,
        proposed_coupon_samples=dict(
            stations=len(stock),
            settings_per_station=15,
            minimum_bend_mm=min(
                v["min_radius_mm"] for s in stock for v in s["settings"]
            ),
            minimum_independent_gap_mm=min(s["min_independent_gap_mm"] for s in stock),
            worst_joint_holding_nm=max(
                np.abs(s["joint_holding_limits_nm"]).max() for s in stock
            ),
        ),
        max_predicted_frame_shift_mm=max(
            s["max_anchor_displacement_mm"] for s in structure["stations"]
        ),
        physical_acceptance="pending measured stock, drive and first-article cell",
        sha256={
            str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest() for f in files
        },
    )
    (OUT / "verification.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
