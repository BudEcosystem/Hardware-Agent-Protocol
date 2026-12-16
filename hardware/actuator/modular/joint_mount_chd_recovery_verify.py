"""Replay the workcell, packet and camera evidence for a focus-seat recovery experiment."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from joint_mount_chd_workcell_mount_trial import acceptance, CASE, InclinedMount
from joint_mount_chd_camera_loss import dial_values
from joint_mount_chd_claude_verify import (
    verify_phase,
    counterfactual,
    verify_steps,
    installation,
    rate_enrollment,
    LAYOUT,
    CandidateLayout,
    check,
    replay,
    render,
    REPLAY_MODEL_DIGEST,
)
from joint_mount_chd_provider_hold_load import holding_load
from joint_mount_chd_refusal_state import endpoint_summary
from pickup_rack import radial, target


def read(path):
    return json.loads(path.read_bytes())


def holding(live, start, end):
    return holding_load(
        live,
        dict(
            after=end["joints"],
            endpoint=endpoint_summary(start["joints"], end["joints"]),
        ),
        dict(inclination_deg=2, azimuth_deg=170),
    )


def verify(path, expected):
    meta = read(path / "run.json")
    folder = path / CASE
    assert meta["case"] == CASE and meta["capture"][
        "files"
    ] == acceptance.capture_files(folder, 2)
    for name, digest in meta["sources"].items():
        source = Path(__file__).with_name(name)
        if expected == "initial" and name == "joint_mount_chd_recovery.py":
            source = path.parent / "initial-recovery.py"
        assert acceptance.digest(source) == digest
    live = read(folder / "result.json")
    rec = read(folder / "recovery.json")
    offer = read(path / "offer.json") if (path / "offer.json").exists() else None
    obs = rec["observations"]
    moves = live["arm_moves"]
    first = rec["move_count"]
    start = rec["before"]
    layout = CandidateLayout.read(LAYOUT)
    assert live["assembly"] == layout.identity
    if expected == "initial":
        assert offer is None
    else:
        assert offer["assembly"] == layout.identity
        assert offer["last_operation"] == moves[first - 1]["operation_id"]
        assert (
            offer["frame"] == obs[0]["frames"][-1]["frame_id"]
            and offer["work_order"] == path.name
        )
    assert (
        moves[first - 1]["phase"] == "turn focus" and rec["operations"] == moves[first:]
    )
    assert live["answer"]["outcome"] == "unresolved" and not live["passed"]
    prefix = live["trace"]
    assert [t.get("action") for t in prefix if "action" in t] == ["survey_focus"]
    for row in prefix:
        assert (
            row["choices"] == ["survey_focus", "hold"] and row["provider"] == "ollama"
        )
        try:
            action = json.loads(row["reply"]["message"]["content"])["action"]
        except (ValueError, TypeError, KeyError):
            assert row.get("invalid_action") and "action" not in row
        else:
            assert action == row["action"] == "survey_focus"
    assert [o["name"] for o in live["calls"] if o["name"] == "turn_knob"] and all(
        o["args"]["knob"] == "focus" for o in live["calls"] if o["name"] == "turn_knob"
    )
    meta_frame = start["frames"][-1]
    raw = (folder / "frames" / (meta_frame["frame_id"] + ".png")).read_bytes()
    assert sha256(raw).hexdigest() == meta_frame["sha256"]
    assert sha256(render(raw)).hexdigest() == rec["preview_sha256"]
    assert (
        render(raw)
        == (folder / "visual-inputs" / (meta_frame["frame_id"] + ".png")).read_bytes()
    )
    commands = dict(command="withdraw_focus_and_park", **offer) if offer else None
    request = read(path / "request.json") if (path / "request.json").exists() else None
    if expected == "parked":
        assert request == commands and rec["state"] == "parked" and len(obs) == 5
        assert [m["phase"] for m in moves[first:]] == ["withdraw focus", "park"]
        assert all(m["lease"] and m["state"] == "completed" for m in moves[first:])
    else:
        assert not moves[first:] and len(obs) == 1
        if expected == "initial":
            assert (
                not request
                and rec["state"] == "stopped"
                and rec["reason"] == "camera sequence discontinuity"
            )
            assert obs[0]["frames"][0]["seq"] > meta_frame["seq"] + 1
        elif expected == "expired":
            assert (
                not request
                and rec["state"] == "held"
                and rec["reason"] == "request window elapsed"
            )
        else:
            assert request == read(path.parent / "park/request.json")
            assert request and request != commands and rec["state"] == "stopped"
            assert rec["reason"] == "request does not match the observed work order"
    # Do not infer stable dials from a motion command's completion flag.
    reference = dial_values(start["dials"])
    camera = [
        f for c in live["calls"] if c["name"] == "stream_frames" for f in c["result"]
    ]
    j = next(i for i, f in enumerate(camera) if f == meta_frame)
    bursts = [f for s in obs for f in s["frames"]]
    assert (
        camera[j + 1 :] == bursts
        and live["answer"]["frame_id"]
        == (meta_frame if expected == "initial" else bursts[-1])["frame_id"]
    )
    prev = start
    max_delta = 0
    for i, s in enumerate(obs):
        a, b = prev["joints"], s["joints"]
        status = endpoint_summary(a, b)["net_arm_endpoint"]
        assert status == ("different_endpoint" if i in (2, 3) else "same_endpoint")
        assert (
            s["dials"]["epoch"] == prev["dials"]["epoch"]
            and s["dials"]["sequence"] > prev["dials"]["sequence"]
        )
        for frame in s["frames"]:
            at_shutter = live["transmission"]["exposure_dials"][frame["frame_id"]]
            for name, actual in dial_values(s["dials"]).items():
                max_delta = max(
                    max_delta,
                    abs(actual - reference[name]),
                    abs(at_shutter[name] - reference[name]),
                )
        prev = s
    assert max_delta <= 0.05
    last_seq = meta_frame["seq"]
    for sample in obs:
        seq = [f["seq"] for f in sample["frames"]]
        assert (
            len(seq) == 3
            and seq[0] > last_seq
            and seq == list(range(seq[0], seq[0] + 3))
        )
        last_seq = seq[-1]
    assert all(
        f["frame_id"].rsplit("-", 1)[0] == meta_frame["frame_id"].rsplit("-", 1)[0]
        for f in bursts
    )
    mount = InclinedMount(2, 170)
    manifest, pin = rate_enrollment(CASE)
    spec = read(manifest)
    task = spec["cases"][CASE]
    assert pin == meta["capture"]["enrollment"]
    with installation(CASE, task):
        assert verify_phase(folder, task, spec, read(folder / "parked-gate.json"))
        assert read(folder / "replay.json") == replay(folder, live)
        check(
            CASE,
            root=path,
            fixed_route=False,
            layout_path=LAYOUT,
            gravity_m_s2=mount.gravity,
            drive_duty=True,
            per_operation_duty=True,
        )
        shutters = counterfactual(folder, task, live)
    assert shutters["max_shifted_rms_dn"] < 1.2
    steps = verify_steps(folder, live, require_anchor=True)
    assert (
        len(live["transmission"]["exposure_dials"])
        == len(camera) + steps["moving_frames"]
    )
    result = dict(
        expected=expected,
        mechanical_state=rec["state"],
        inspection=live["answer"]["outcome"],
        model=live["model"],
        model_replies=len(prefix),
        setup_operations=first,
        recovery_operations=len(moves) - first,
        recovery_frames=len(bursts),
        exposures=len(live["transmission"]["exposure_dials"]),
        steps=steps,
        max_observed_dial_change_deg=max_delta,
        dials=reference,
        seated_load=holding(live, start, obs[0]),
        run_sha256=acceptance.digest(path / "run.json"),
    )
    if expected == "parked":
        qseated, qclear, qpark = (
            np.asarray(obs[i]["joints"]["value"]) for i in (1, 2, 4)
        )
        station = live["station_angles_deg"]["focus"]
        for q, nominal in [
            (qclear, target(station, seated=False, roll=qseated[-1])),
            (qpark, target(0, seated=False, roll=0)),
        ]:
            np.testing.assert_allclose(q, nominal, rtol=0, atol=0.02)
        np.testing.assert_allclose(qclear[-1], qseated[-1], rtol=0, atol=360 / 65536)
        axis = radial(station)
        translation = layout.frames(qseated)[1][:3, 3] - layout.frames(qclear)[1][:3, 3]
        result["withdrawal_axial_mm"] = float(translation @ axis)
        result["withdrawal_transverse_mm"] = float(
            np.linalg.norm(translation - (translation @ axis) * axis)
        )
        assert abs(result["withdrawal_axial_mm"] - 25) < 0.25
        result["parked_load"] = holding(live, obs[-2], obs[-1])
        duty = read(path / "drive-duty.json")["operations"][first:]
        assert [op["operation"] for op in duty] == [
            m["operation_id"] for m in moves[first:]
        ]
        duration = sum(o["duration_s"] for o in duty)
        transient = np.sum([op["integral_nm2_s"] for op in duty], axis=0)
        old = np.square(result["seated_load"]["nominal_gravity_nm"])
        new = np.square(result["parked_load"]["nominal_gravity_nm"])
        # Compare both choices at the same time measured from the start of withdrawal.
        result["equal_elapsed_time_comparison"] = dict(
            recovery_motion_s=duration,
            moving_integral_nm2_s=transient.tolist(),
            seated_gravity_nm2=old.tolist(),
            parked_gravity_nm2=new.tolist(),
            savings_at_600s_nm2_s=(
                600 * old - (transient + (600 - duration) * new)
            ).tolist(),
            savings_total_at_600s_nm2_s=float(
                (600 * old - transient - (600 - duration) * new).sum()
            ),
        )
        # Camera host times and simulated trajectory durations are separate clocks.
        # As a sensitivity bound, charge the entire observed recovery interval a
        # second time as powered dwell at the worst of its three measured poses.
        import mujoco
        from joint_mount_chd_trial import candidate_scene

        xml, _ = candidate_scene(layout, live["station_angles_deg"])
        plant = mujoco.MjModel.from_xml_string(xml)
        plant.opt.gravity[:] = mount.gravity
        data = mujoco.MjData(plant)
        data.qpos[:] = np.deg2rad(qclear)
        mujoco.mj_forward(plant, data)
        withdrawn = np.square(data.qfrc_bias.copy())
        host_seconds = (
            obs[-1]["frames"][-1]["host_ns"] - obs[0]["frames"][-1]["host_ns"]
        ) * 1e-9
        assert 0 < host_seconds < 600 - duration
        cost = transient + (600 - duration) * new
        headroom = 600 * old - cost
        pause_penalty = host_seconds * (np.maximum.reduce((old, withdrawn, new)) - new)
        result["equal_elapsed_time_comparison"].update(
            initial_wait_through_confirmation_host_s=host_seconds,
            withdrawn_gravity_nm=data.qfrc_bias.tolist(),
            uninterrupted_seated_total_nm2_s=float((600 * old).sum()),
            recovery_then_park_total_nm2_s=float(cost.sum()),
            lower_savings_with_extra_host_interval_nm2_s=(
                headroom - pause_penalty
            ).tolist(),
            lower_savings_total_with_extra_host_interval_nm2_s=float(
                (headroom - pause_penalty).sum()
            ),
            assumption="600 s from the reconciled seated pose. Sensitivity charges the complete host-camera interval in addition to modeled motion as dwell at the largest observed endpoint gravity torque per joint. External process forces, cable drag, temperature and drive losses are outside this nominal duty calculation.",
        )
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("expected", choices=["parked", "expired", "stale", "initial"])
    args = p.parse_args()
    token = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        result = verify(args.folder.resolve(), args.expected)
        acceptance.save(args.folder / "verification.json", result)
        print(
            result["mechanical_state"],
            result["setup_operations"],
            result["recovery_operations"],
            result["exposures"],
        )
    finally:
        REPLAY_MODEL_DIGEST.reset(token)
