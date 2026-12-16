"""Replay live stop conditions, refine the timestep and compare identical trigger states."""

import json
import numpy as np
from joint_mount_chd_commission import COMM, MESH
from joint_mount_chd_engaged_stop import FOLDER, DEST
from joint_mount_chd_layout import CandidateLayout, digest
from joint_mount_chd_stop_feedback import powered_run
from joint_mount_chd_stop_live import CASES
from joint_mount_chd_trial import candidate_rack


def read(path):
    return json.loads(path.read_bytes())


def verify(destination=DEST / "acceptance.json"):
    layout = CandidateLayout.read(FOLDER / "layout.json")
    plant = candidate_rack(layout, MESH, COMM / "acquisition", [])(layout)
    source = FOLDER / "signed-bead/result.json"
    series = read(DEST / "cases.json")
    signed = read(source)
    moves = {
        m["operation_id"]
        for m in signed["arm_moves"]
        if m["phase"].split()[0] in ("turn", "insert", "withdraw")
    }
    assert series["episode"] == digest(source) and series["assembly"] == layout.identity
    rows = series["records"]
    keys = {
        (r["operation"], r["trigger"], r["model"], r["delay_ms"], r["rate_deg_s2"])
        for r in rows
    }
    assert (
        len(keys) == len(rows) == len(moves) * 9 * 2 * 3 * 3
        and {r["operation"] for r in rows} == moves
    )
    assert not any(r["violations"] for r in rows)
    cad = read(DEST / "step-fit.json")
    observations = cad["observations"]
    evidence = {}
    different_dt = []
    live = []
    for name in CASES:
        file = DEST / name / "result.json"
        r = read(file)
        data = r["integration"]["result"]
        assert (
            r["enrollment"]
            == signed["installation_evidence"]["multi_camera_scanner"]["enrollment"]
        )
        assert r["source_operation"] in moves and r["assembly"] == layout.identity
        assert data["command_clock"]["time_ms"] == data["effective_delay_ms"]
        assert (
            data["powered_rest"]
            == r["verified_powered_hold"]
            == (name != "stale-command")
        )
        assert np.array_equal(r["reported_deg"], data["final_position_deg"])
        if name == "stale-command":
            assert not data["powered_rest"] and r["retry"]["effect"] == "none"
        evidence[name] = digest(file)
        for step in (0.002, 0.001, 0.0005):
            sim = powered_run(
                plant,
                data["start_deg"],
                data["trigger_velocity_deg_s"],
                data["settings"],
                step_s=step,
            )
            assert sim["powered_rest"] == data["powered_rest"] and bool(
                sim["phase_failure"]
            ) == bool(data["phase_failure"])
            assert sim["command_clock"] == data["command_clock"]
            if step == 0.002:
                np.testing.assert_array_equal(
                    sim["encoder_counts"], data["encoder_counts"]
                )
                np.testing.assert_allclose(
                    sim["axial_margin_mm"], data["axial_margin_mm"], atol=1e-10, rtol=0
                )
            different_dt.append(
                dict(
                    case=name,
                    step_ms=1000 * step,
                    peak_drive_nm=sim["peak_drive_nm"],
                    fault=sim["phase_failure"],
                    powered_rest=sim["powered_rest"],
                    floor_margin_mm=sim["min_floor_margin_mm"],
                    residual_nm=sim["load_residual_nm"],
                )
            )
        c = [x for x in observations if x["case"] == name]
        assert {x["end_float_mm"] for x in c} == {-0.15, 0, 0.15}
        assert (max(x["intersection_mm3"] for x in c) > 1e-5) == (
            name == "stale-command"
        )
        live.append(
            dict(
                case=name,
                minimum_step_distance_mm=min(x["minimum_distance_mm"] for x in c),
                maximum_step_intersection_mm3=max(x["intersection_mm3"] for x in c),
                trigger_fraction=r["trigger_fraction"],
                decision=r["decision"],
                stop_outcome=r["stop"]["outcome"],
            )
        )
    common = read(DEST / "stale-command/result.json")["integration"]["result"]
    matched = {}
    for name in CASES:
        sim = powered_run(
            plant,
            common["start_deg"],
            common["trigger_velocity_deg_s"],
            dict(knob="focus", **CASES[name]),
            step_s=0.001,
        )
        matched[name] = dict(
            powered_rest=sim["powered_rest"],
            last_deg=sim["final_position_deg"],
            fault=sim["phase_failure"],
            first_or_scheduled_stop_ms=sim["effective_delay_ms"],
            clock_cause=sim["command_clock"]["cause"],
            floor_margin_mm=sim["min_floor_margin_mm"],
        )
    assert (
        matched["nominal"]["last_deg"] == matched["command-expiry"]["last_deg"]
        and matched["stale-command"]["fault"]
    )
    summary = dict(
        assembly=layout.identity,
        source_sha256=digest(source),
        grid_sha256=digest(DEST / "cases.json"),
        live_sha256=evidence,
        cad_sha256=digest(DEST / "step-fit.json"),
        checked_stops=len(rows),
        operations=len(moves),
        geometry_pass=sum(not x["violations"] for x in rows),
        minimum_floor_margin_mm=min(
            x["floor_margin_mm"] for x in rows if x["floor_margin_mm"] is not None
        ),
        minimum_inlet_margin_mm=min(
            x["inlet_margin_mm"] for x in rows if x["inlet_margin_mm"] is not None
        ),
        maximum_lateral_mm=max(x["lateral_mm"] or 0 for x in rows),
        peak_drive_nm=max(x["peak_drive_nm"] for x in rows),
        maximum_wrist_travel_deg=max(abs(x["wrist_travel_deg"]) for x in rows),
        live=live,
        refinement=different_dt,
        matched=matched,
    )
    destination.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    verify()
