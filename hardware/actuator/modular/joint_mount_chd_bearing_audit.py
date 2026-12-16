"""Verify signed live runs, differentiated refusal causes and bearing load/pose study outputs."""

import argparse
import json

from joint_mount_chd_layout import OUT, digest
from joint_mount_chd_reversal_audit import check
from joint_mount_chd_visual_audit import audit as visual_audit
from rack_bead_focus import replay

ROOT = OUT / "simulation/13000/bearing-gravity"
DEST = OUT / "bearing-loads"


def read(path):
    return json.loads(path.read_text())


def audit(case, *, expected_field="zeiss-lls7"):
    folder = ROOT / case
    live = read(folder / "result.json")
    mech = read(folder / "mechanics.json")
    spec = mech["bearing_gravity"]
    assert (
        live["installation_evidence"]["admitted"]
        and live["transmission"]["field"] == expected_field
    )
    assert mech["reversal"]["paired_feedback"] and len(live["arm_moves"]) == len(
        mech["reversal"]["history"]
    )
    records = mech["contacts"]
    outcome = live["answer"]["outcome"]
    if outcome in ("done", "exposure_limited"):
        visual_audit(case, root=ROOT)
        visual = read(folder / "visual-audit.json")
        assert (
            live["passed"] == visual["passed"]
            and visual["outcome"] == outcome
            and all(c["acknowledged"] for c in visual["image_derived_corrections"])
        )
        if expected_field == "zeiss-lls7":
            assert {c["knob"] for c in visual["image_derived_corrections"]} == {
                "stage_x",
                "stage_y",
            }
        optical = dict(
            centering_px=visual["final_xy_error_px"],
            focus_sections=visual["final_z_error_sections"],
        )
        if outcome == "exposure_limited":
            if live["passed"]:
                assert visual["exposure_limit_evidence"]["sufficient"]
            optical["exposure_limit_evidence"] = visual["exposure_limit_evidence"]
    elif not live["fault"] and outcome == "unresolved":
        check(case, root=ROOT, fixed_route=False)
        assert replay(folder, live) == read(folder / "replay.json")
        last = live["trace"][-1]
        assert not live["passed"] and all(r["admitted"] for r in records)
        assert all(m["state"] == "completed" for m in live["arm_moves"])
        if last.get("action") == "hold":
            assert live["answer"]["reason"] == "model held the acquisition"
            optical = dict(hold=live["answer"]["reason"], decision_id=last["result_id"])
        elif (folder / "site-shutters.json").exists():
            from joint_mount_chd_site_audit import verify_early
            optical = verify_early(folder, live)
            visual_audit(case, root=ROOT)
        elif last.get("action")=="survey_focus" and live["answer"]["reason"]=="spot peak outside acquired bracket":
            from statistics import median
            samples=live["answer"]["focus_samples"]
            turns=[c for c in live["calls"] if c["name"]=="turn_knob"]
            assert [c["args"] for c in turns]==[dict(knob="focus",target_deg=q) for q in (-60,-40,-20,0,20,40,60)]
            bursts=[c["result"] for c in live["calls"] if c["name"]=="stream_frames"]
            assert len(bursts)==len(samples)+1
            for s,b in zip(samples,bursts[1:],strict=True):
                assert s["frame_ids"]==[f["frame_id"] for f in b] and s["signal_dn"]==median(f["spot_signal_dn"] for f in b)
            best=max(samples,key=lambda s:s["signal_dn"])
            assert best in (samples[0],samples[-1])
            optical=dict(hold=live["answer"]["reason"],peak_dial_deg=best["dial_deg"])
        elif (
            last.get("action") == "refine_focus"
            and live["answer"]["reason"]
            == "spot signal did not recover after returning to focus"
        ):
            from statistics import median
            from rack_bead_focus import axial_center

            visual_audit(case, root=ROOT)
            samples = [
                s for s in live["answer"]["focus_samples"] if s["stage"] == "refine"
            ]
            fit = axial_center(
                [s["dial_deg"] for s in samples], [s["signal_dn"] for s in samples]
            )
            calls = [
                c for c in live["calls"] if c["name"] in ("turn_knob", "stream_frames")
            ]
            assert calls[-2]["args"] == dict(
                knob="focus", target_deg=round(fit["center_deg"], 3)
            )
            best = max(s["signal_dn"] for s in samples)
            measured = median(f["spot_signal_dn"] for f in calls[-1]["result"])
            assert measured < 0.94 * best
            optical = dict(
                hold=live["answer"]["reason"], best_signal=best, return_signal=measured
            )
        elif "confirmed_measurement" in last:
            visual_audit(case, root=ROOT)
            assert last["confirmed_measurement"]["status"] == "hold"
            optical = dict(hold=live["answer"]["reason"], frame_id=last["frame_id"])
        else:
            assert last.get("visual_measurement", {}).get("status") == "hold"
            preview = folder / "visual-inputs" / (last["frame_id"] + ".png")
            assert digest(preview) == last["preview_sha256"]
            optical = dict(hold=live["answer"]["reason"], frame_id=last["frame_id"])
    else:
        check(case, root=ROOT, fixed_route=False)
        assert replay(folder, live) == read(folder / "replay.json")
        last = live["arm_moves"][-1]
        assert (
            outcome == "unresolved" and not live["passed"] and last["state"] == "failed"
        )
        assert last["effect"] == "none" and not last["error"]["mayHaveActed"]
        if last["phase"] == "turn light":
            attempt = mech["reversal"]["history"][-1]
            assert attempt["samples"] == 0 and not attempt["accepted"]
            assert all(r["admitted"] for r in records)
            assert (
                last["error"]["message"]
                == attempt["reason"]
                == "supply 4 finite joint angles in ±65 degrees"
            )
            assert abs(attempt["segments"][-1]["target_upstream_deg"][-1]) > 65
            assert attempt["initial_output_deg"] == attempt["last_screened_output_deg"]
        else:
            assert (
                last["phase"] == "insert focus"
                and not records[-1]["admitted"]
                and records[-1]["station"] == "focus"
            )
            assert all(v == 0 for v in live["final_dials"].values()) and not live["motion_bursts"]
        optical = None
    replayed = read(folder / "audit.json")
    camera = read(folder / "replay.json")
    res = dict(
        case=case,
        simulated_bearing_nm_rad=spec["stiffness_nm_rad"],
        focus_guide_n_mm=(
            None
            if "focus_guide_compliance_yz_mm_n" in mech
            else mech.get("focus_guide_stiffness_n_mm", 100)
        ),
        outcome=outcome,
        inspection_passed=live["passed"],
        leased_operations=len(live["arm_moves"]),
        frames=len(camera["frames"]),
        moving_frames=camera["during_motion"],
        source_pixels=camera["source_pixels"],
        max_rms_dn=camera["max_rms_dn"],
        model_calls=len(live["trace"]),
        optical=optical,
        max_bearing_shift_mm=spec["max_home_registered_bearing_shift_mm"],
        min_focus_capture_margin_mm=min(
            (
                r["free_capture_margin_mm"]
                for r in records
                if r["station"] == "focus"
                and r.get("free_capture_margin_mm") is not None
            ),
            default=None,
        ),
        max_lateral_mm=max(
            (r["max_lateral_mm"] for r in records if "max_lateral_mm" in r),
            default=None,
        ),
        max_guide_radial_n=max(
            (r["peak_radial_n"] for r in records if "peak_radial_n" in r), default=None
        ),
        max_loaded_drive_nm=replayed["peak_guide_loaded_drive_nm"],
        observed_refusal=(
            None
            if optical
            else dict(
                reason=live["fault"],
                operation=last["operation_id"],
                effect=last["effect"],
            )
        ),
        source_sha256={
            f: digest(folder / f)
            for f in ("mechanics.json", "result.json", "replay.json", "audit.json")
        },
    )
    if "focus_local_process_force_n" in mech:
        res["focus_process_force_n"] = mech["focus_local_process_force_n"]
        res["focus_guide_force_ceiling_n"] = mech["focus_guide_force_ceiling_n"]
        assert all(
            r["local_process_force_n"] == res["focus_process_force_n"]
            for r in records
            if r["station"] == "focus"
        )
    if "focus_guide_compliance_yz_mm_n" in mech:
        res["focus_guide_compliance_yz_mm_n"] = mech["focus_guide_compliance_yz_mm_n"]
    (folder / "bearing-audit.json").write_text(json.dumps(res, indent=2) + "\n")


def summarize():
    expected = {
        "k30000": (30000, 100, "unresolved"),
        "k60000": (60000, 100, "unresolved"),
        "k60000-guide150": (60000, 150, "done"),
        "k100000": (100000, 100, "done"),
    }
    loads = read(DEST / "acceptance.json")
    for filename, checksum in loads["output_sha256"].items():
        assert digest(DEST / filename) == checksum
    sweep = read(DEST / "insertion-sweep.json")["cases"]
    ids = []
    total_frames = total_ops = 0
    hashes = {}
    for name, (stiffness, guide, outcome) in expected.items():
        folder = ROOT / name
        report = read(folder / "bearing-audit.json")
        assert (
            report["simulated_bearing_nm_rad"],
            report["focus_guide_n_mm"],
            report["outcome"],
        ) == (stiffness, guide, outcome)
        (replay,) = [
            r
            for r in sweep
            if r["self_weight_tilt"]
            and r["bearing_nm_rad"] == stiffness
            and r["focus_guide_stiffness_n_mm"] == guide
        ]
        assert (replay["passing"] == 5) == report["inspection_passed"]
        if name == "k30000":
            assert (
                report["min_focus_capture_margin_mm"] < 0
                and report["max_lateral_mm"] is None
            )
        elif name == "k60000":
            assert (
                report["min_focus_capture_margin_mm"] > 0
                and report["max_lateral_mm"] > 0.25
            )
        else:
            assert (
                report["max_lateral_mm"] <= 0.25
                and report["optical"]["centering_px"] <= 1.5
            )
        for n, h in report["source_sha256"].items():
            assert digest(folder / n) == h
        ids.extend(r["result_id"] for r in read(folder / "result.json")["trace"])
        total_frames += report["frames"]
        total_ops += report["leased_operations"]
        hashes[str((folder / "bearing-audit.json").relative_to(OUT))] = digest(
            folder / "bearing-audit.json"
        )
    for n in (
        "acceptance.json",
        "insertion-sweep.json",
        "home-registration.json",
        "bearing-review.pdf",
    ):
        hashes[str((DEST / n).relative_to(OUT))] = digest(DEST / n)
    assert len(set(ids)) == len(ids)
    (DEST / "campaign.json").write_text(
        json.dumps(
            dict(
                model_calls=len(ids),
                frames=total_frames,
                leased_operations=total_ops,
                simulation_cases=len(expected),
                bearing_capacity_physically_validated=False,
                sha256=hashes,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", nargs="*")
    p.add_argument("--summary", action="store_true")
    args = p.parse_args()
    if not args.case and not args.summary:
        p.error("provide a case or --summary")
    for case in args.case:
        audit(case)
    if args.summary:
        summarize()
