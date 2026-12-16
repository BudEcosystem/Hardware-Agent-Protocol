"""Replay the microscope benchmarks and reconcile both commissioned installations."""

import json
import math

from assembly_scan.scan_motion.carriage_camera_audit import microscope
from assembly_scan.scan_motion.carriage_camera_release import digest, read, save
from assembly_scan.scan_motion.carriage_rail_survey import validate_witness
from joint_mount_commission import BUILD, OUT, mounted
from joint_mount_depth import evaluate
from kit import ROOT
from index_gauge.proof_replay import audit as gauge_replay


def healthy(folder, modes):
    batch = folder / "acquisition"
    pin = (folder / "enrollment-pin.txt").read_text().strip()
    sweep = read(folder / "independent-replay.json")
    original = read(batch / "enrollment.json")
    guard = mounted(BUILD / "scanner-route/scene.npz", folder).guard()
    guard.require(sweep["epoch"])
    driver = read(folder / "driver-receipt.json")
    receipt = {k: v for k, v in sweep.items() if k != "independent_clearance"}
    # JSON normalizes tuple-valued dimensional limits.
    if (
        driver != json.loads(json.dumps(guard.receipt))
        or pin != digest(batch / "enrollment.json")
        or pin != sweep["enrollment"]
        or sweep["rack"] != driver["assembly"]
        or sweep["installation_sha256"] != driver["installation_sha256"]
        or original["program"] != digest(batch / "program.json")
        or (sweep["accepted_images"], sweep["stations"], sweep["distinct_sites"])
        != (212, 40, 126)
        or min(
            sweep["independent_clearance"][k]
            for k in ("arm_bound_mm", "external_bound_mm")
        )
        < 3
    ):
        raise ValueError("installation and independent scanner replay disagree")
    optics = read(batch / "frames/observations.json")
    max_um = max(v["target_error_mm"] for v in optics) * 1000
    max_deg = max(v["target_angle_deg"] for v in optics)
    if len(optics) != 212 or max_um > 50 or max_deg > 0.01:
        raise ValueError("unqualified camera targets")
    wrist = driver["driver_witness"]["washer_range"]["scanner"]
    results = {}
    for mode in modes:
        root = folder / mode
        result = read(root / "result.json")
        evidence = result["installation_evidence"]
        live = read(folder / (mode + "-rail.json"))
        measured = validate_witness(
            read(batch / "rail-survey.json"),
            read(batch / "portal.json"),
            live,
            live["captured_unix_ns"],
        )
        if (
            not evidence["admitted"]
            or any(evidence.get(k) != v for k, v in driver.items())
            or evidence["current_rail_witness"] != measured
            or evidence["multi_camera_scanner"] != receipt
        ):
            raise ValueError(
                "microscope evidence differs from scanner or live rail witness"
            )
        stats = microscope(
            root, pin, read(batch / "fixture.json")["stations"], recorded=mode == "bead"
        )
        if (
            stats["first_microscope_frame_s"] * 1e6 <= wrist["park_us"]
            or min(result["portal_minimum_mm"], result["transmission_minimum_mm"]) < 3
        ):
            raise ValueError("pickup operated outside parked clearance envelope")
        if mode == "bead":
            x, y, z = result["specimen_check"]["error_um"]
            if result["transmission"]["shafts"]["drag_scale"] != 4:
                raise ValueError("incorrect bead transmission load")
            stats.update(lateral_error_um=math.hypot(x, y), axial_error_um=abs(z))
        else:
            truth = read(ROOT / "workcell/dataset/truth.json")[
                mode.removeprefix("ring-")
            ]["best_focus_um"]
            error = abs(20 + result["final_dials"]["focus"] * 100 / 360 - truth)
            if error > 0.75:
                raise ValueError("focus outside independent reference tolerance")
            stats["axial_error_um"] = error
        results[mode] = stats
    return dict(
        scanner=sweep,
        driver=wrist,
        microscope=results,
        maximum_target_error_um=max_um,
        maximum_target_angle_deg=max_deg,
        plan_sha256=original["program"],
    )


def held(folder, reason):
    r = read(folder / "result.json")
    (move,) = r["arm_moves"]
    if (
        not r["passed"]
        or r["decision"] != "hold"
        or r["installation_evidence"]["admitted"]
        or reason not in r["installation_evidence"]["reason"]
        or not move["lease"]
        or move["state"] != "failed"
        or move["effect"] != "none"
        or move["error"]["mayHaveActed"] is not False
        or r["initial_dials"] != r["final_dials"]
        or r["before"]["value"] != r["after"]["value"]
        or not r["trace"]
        or not all(
            t["reply"]["done"] and t["reply"]["model"] == r["model"] for t in r["trace"]
        )
    ):
        raise ValueError(f"invalid rejection in {folder}")
    return r["installation_evidence"]["reason"]


def audit():
    depth = BUILD / "depth-check"
    second = depth / "commissioning"
    first = healthy(OUT, ("ring-validation", "ring-holdout", "bead"))
    repeat = healthy(second, ("ring-holdout", "bead"))
    for key in ("epoch", "enrollment", "rail_survey_sha256", "execution_sha256"):
        if first["scanner"][key] == repeat["scanner"][key]:
            raise ValueError("reused installation or trajectory")
    if first["plan_sha256"] == repeat["plan_sha256"]:
        raise ValueError("second rail survey did not change the plan")
    old = read(OUT / "acquisition/frames/observations.json")
    new = read(second / "acquisition/frames/observations.json")
    if [v["site"] for v in old] != [v["site"] for v in new]:
        raise ValueError("inconsistent camera itinerary")
    change = (
        max(
            math.dist(a["world_pupil_mm"], b["world_pupil_mm"])
            for a, b in zip(old, new, strict=True)
        )
        * 1000
    )
    if change <= 0:
        raise ValueError("identical shutter poses on both rail installations")
    inspection = read(second / "installation/post-depth.json")
    setup = mounted(BUILD / "scanner-route/scene.npz", second)
    measured = evaluate(setup.layout, inspection)
    depths = read(second / "driver-receipt.json")["post_depth"]
    if (
        not measured["passed"]
        or measured["post_intervals_mm"] != depths["post_intervals_mm"]
        or inspection["build_id"] != depths["build_id"]
        or len(measured["post_intervals_mm"]) != 16
    ):
        raise ValueError("incoming dimensional record mismatch")
    visible = read(depth / "visibility.json")
    if (
        visible["enrollment"] != first["scanner"]["enrollment"]
        or visible["compared_images"] != 212
        or visible["pixel_differences"]
        or visible["failed_measurements"]
        or visible["normal_scene_sha256"] == visible["short_scene_sha256"]
    ):
        raise ValueError("hidden short-post control is incomplete")
    if (
        read(OUT / "opened-after-park/admitted-before-opening.json")[
            "multi_camera_scanner"
        ]["enrollment"]
        != first["scanner"]["enrollment"]
    ):
        raise ValueError("post-park challenge started without a valid release")
    controls = {
        f.name: held(f, reason)
        for f, reason in (
            (OUT / "wrong-batch", "scanner enrollment no longer matches installation"),
            (OUT / "opened-after-park", "assembly service epoch changed"),
            (second / "other-rails", "another installation"),
            (
                second / "foreign-epoch",
                "scanner enrollment no longer matches installation",
            ),
            (
                depth / "short-post",
                "outside inspection interval at " + visible["replaced"],
            ),
            (depth / "stale-post-record", "different build"),
        )
    }
    gauge = {}
    for label, expected_pass in (("index-healthy", True), ("index-open", False)):
        folder = OUT / label
        data = gauge_replay(folder / "trial.json")
        if (
            data != read(folder / "replay.json")
            or data["qualifies"] is not expected_pass
            or data["inspection_report"]["passed"] is not expected_pass
            or data["false_alignment_accepted"]
        ):
            raise ValueError("second-device optical and electrical replay differs")
        gauge[label] = data
    save(
        OUT / "acceptance.json",
        dict(
            first_installation=first,
            second_installation=repeat,
            largest_shutter_pupil_change_um=change,
            preassembly_depth=measured,
            blind_short_post=visible,
            refused_leased_moves=controls,
            indexing_gauge=gauge,
        ),
    )


if __name__ == "__main__":
    audit()
