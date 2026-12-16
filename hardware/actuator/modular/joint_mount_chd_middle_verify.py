"""Verify source pins, live model receipts, microscope exposures and cable clearance on replay."""

import argparse
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
import mujoco
import numpy as np

from joint_mount_chd_recorded_source import recorded_source
from joint_mount_chd_middle_inspection import MiddleMount, balls
from joint_mount_chd_middle_cable import BASE, DEST, LEADS
from joint_mount_chd_clamped_microscope import (
    CASE,
    GEOMETRY,
    INSTALLATION,
    LAYOUT,
    PROVENANCE,
    acceptance,
)
from joint_mount_chd_loop_verify import (
    CandidateLayout,
    REPLAY_MODEL_DIGEST,
    candidate_scene,
    check,
    counterfactual,
    installation,
    rate_enrollment,
    read,
    receipt,
    verify_field,
    verify_index,
    verify_steps,
)
from joint_mount_chd_routed_inspection import compiled_digest
from joint_mount_chd_routed_verify import rejected_rigid, stand_clearance
from joint_mount_chd_refusal_state import terminal_state
from joint_mount_chd_swept_cable import chain
from joint_mount_chd_clamp_motion import velocities, triggers
from joint_mount_chd_clamp_pad_verify import stops
from kit import Layout


def clearances(q, mount):
    u, ix = np.unique(q[:, 1], return_inverse=True)
    kit = Layout.read(BASE / "layout.json")
    pos = np.array([mount.stand_x_mm, mount.stand_y_mm, mount.stand_height_mm / 2])
    size = np.array([6.0, 6.0, mount.stand_height_mm / 2])
    out = {}
    for lead in LEADS:
        p, r = balls(u, lead, 32)
        gap = np.inf
        for i in range(0, len(q), 2048):
            sl = slice(i, i + 2048)
            f = chain(kit, q[sl])["4-fixed"]
            centers = p[ix[sl]] @ f[:, :3, :3].transpose(0, 2, 1) + f[:, None, :3, 3]
            distances = np.linalg.norm(np.maximum(0, abs(centers - pos) - size), axis=2)
            gap = min(gap, float((distances - np.repeat(r[ix[sl]], 32, axis=1)).min()))
        out[f"middle_{lead.lane}_mm"] = gap
    out["wrist_mm"] = stand_clearance(q, mount)
    return out


def run(name):
    here = Path(__file__).parent
    sources = [
        *PROVENANCE,
        GEOMETRY,
        *(
            here / filename
            for filename in (
                "joint_mount_chd_routed_inspection.py",
                "joint_mount_chd_swept_cable.py",
                "joint_mount_chd_distal_cable.py",
                "joint_mount_chd_middle_cable.py",
                "joint_mount_chd_middle_inspection.py",
            )
        ),
    ]
    verify_run(
        DEST / name,
        LEADS,
        MiddleMount,
        {p.name: p for p in sources},
        clearances,
        "J2-to-J3 channel",
    )


def verify_run(
    out,
    leads,
    mount_type,
    sources,
    cable_clearances,
    refusal_label,
    rejected_check=None,
    case_name=CASE,
    closeout_analysis=None,
    expected_fault=None,
):
    data = out / case_name
    spec = read(out / "installation.json")
    live = read(data / "result.json")
    assert (
        spec["state"] == "acquired"
        and spec["model_sha256"] == acceptance.CHECKPOINT
        and spec["leads"] == [asdict(lead) for lead in leads]
    )
    assert spec["capture"]["files"] == acceptance.capture_files(data, 2)
    assert spec["sources"] == {
        name: acceptance.digest(recorded_source(out, path, name))
        for name, path in sources.items()
    }
    ids = set()
    start, end = [datetime.fromisoformat(spec[k]) for k in ("started_at", "ended_at")]
    for t in live["trace"]:
        proof = receipt(t["reply"])
        uid = proof["result_id"]
        assert (
            uid == t["result_id"]
            and uid not in ids
            and proof["resolved_models"] == [live["model"]]
        )
        assert start <= datetime.fromisoformat(t["reply"]["created_at"]) <= end
        ids.add(uid)
    assert ids
    cfg = spec["mount"]
    mount = mount_type(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=cfg["stand_height_mm"],
    )
    assert cfg["clocks"] == list(mount.clocks)
    token = INSTALLATION.set(mount)
    replay = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        xml, _ = candidate_scene(
            CandidateLayout.read(LAYOUT), live["station_angles_deg"]
        )
        m = mujoco.MjModel.from_xml_string(xml)
        m.opt.gravity[:] = mount.gravity
        assert compiled_digest(m) == cfg["built_scenes"]["compiled_workcell"]
        enrolled, pin = rate_enrollment(case_name)
        task = read(enrolled)["cases"][case_name]
        assert pin == spec["capture"]["enrollment"]
        accepted = []
        rejected = []

        closeout_segments = (
            {m["operation_id"]: [] for m in live["arm_moves"][-2:]}
            if closeout_analysis
            else {}
        )

        def observe(move, q):
            if move["operation_id"] in closeout_segments:
                closeout_segments[move["operation_id"]].append(np.deg2rad(q))
            (accepted if move["state"] == "completed" else rejected).append(
                np.deg2rad(q)
            )

        done = live["answer"]["outcome"] == "done"
        limited = live["answer"]["outcome"] == "exposure_limited"
        if limited:
            assert case_name == "indexed-offset-dim"
        with installation(case_name, task):
            assert verify_field(data)["released"]
            check(
                case_name,
                root=out,
                layout_path=LAYOUT,
                fixed_route=False,
                gravity_m_s2=mount.gravity,
                drive_duty=done or limited,
                per_operation_duty=done or limited,
                observe_positions=observe,
            )
            images = counterfactual(data, task, live)["shutters"]
            if done or limited:
                verify_index(data, live, task)
        q = np.concatenate(accepted)
        report = dict(
            outcome=live["answer"]["outcome"],
            model=live["model"],
            model_result_ids=sorted(ids),
            provider_replies=len(ids),
            images=images,
            operations=len(live["arm_moves"]),
            committed_states=len(q),
            compiled_sha256=compiled_digest(m),
            stand_clearance_mm=cable_clearances(q, mount),
            last_phase=live["arm_moves"][-1]["phase"],
        )
        assert (
            all(move["lease"] for move in live["arm_moves"])
            and min(report["stand_clearance_mm"].values()) > 0
        )
        if done or limited:
            assert not rejected
            if expected_fault:
                assert limited and closeout_analysis and not live["passed"]
                assert live["fault"] == expected_fault
            else:
                assert live["passed"] and not live["fault"]
            if limited:
                from rack_bead_focus import MIN_PEAK_DN

                assert report["last_phase"] == (
                    "park" if closeout_analysis and not expected_fault else "turn light"
                )
                proof = live["exposure_limit_evidence"]
                ids_at_gain = proof["verified_gain_frames"]
                gains = [
                    live["transmission"]["exposure_dials"][f]["light"]
                    for f in ids_at_gain
                ]
                projected = live["answer"]["max_gain_projections"]
                streams = [
                    c["result"] for c in live["calls"] if c["name"] == "stream_frames"
                ]
                frames = {f["frame_id"]: f for batch in streams for f in batch}
                assert (
                    proof["sufficient"]
                    and proof["source_signal_ceiling_dn"] + 5 < MIN_PEAK_DN
                )
                assert len(set(ids_at_gain)) == 2 and gains[1] - gains[0] >= 19.7
                assert ids_at_gain[-1] in [f["frame_id"] for f in streams[-1]]
                for fid, gain, proj in zip(ids_at_gain, gains, projected, strict=True):
                    assert frames[fid]["peak_dn"] == proj["peak_dn"]
                    assert abs(gain - proj["dial_deg"]) < 0.15
                    assert 0 < proj["upper_dn"] < MIN_PEAK_DN
                report["exposure_limit"] = dict(proof, minimum_accepted_dn=MIN_PEAK_DN)
            else:
                assert report["last_phase"] == "park"
            report.update(
                steps=verify_steps(data, live, require_anchor=True),
                max_loaded_socket_mm=read(data / "audit.json")[
                    "max_loaded_socket_error_mm"
                ],
                specimen_error_um=live["specimen_check"]["error_um"],
            )
            prev = np.zeros(4)
            paths = {d: [] for d in [0, 20, 80]}
            for segment in accepted:
                v, _ = velocities(segment, prev)
                for tick in triggers(segment, v):
                    for delay, ls in paths.items():
                        ls.append(stops(segment[tick], v[tick], delay)[0])
                prev = segment[-1]
            report["stops"] = {}
            for delay, rows in paths.items():
                q = np.concatenate(rows)
                g = cable_clearances(q, mount)
                assert min(g.values()) > 0
                report["stops"][str(delay)] = dict(
                    samples=len(q), triggers=len(rows), clearances_mm=g
                )
        else:
            last = live["arm_moves"][-1]
            readback = read(data / "refusal-readback.json")
            state = terminal_state(readback)
            assert (
                last["state"] == "failed"
                and refusal_label in last["error"]["message"]
                and all(v == 0 for v in live["final_dials"].values())
            )
            assert (
                state["last_primitive_effect"] == "none"
                and not state["may_have_acted"]
                and not state["readback_errors"]
            )
            committed = [r for r in readback["phases"] if r["state"] == "completed"]
            if committed:
                assert state["net_arm_endpoint"] == "different_endpoint"
                previous = committed[-1]
                assert any(
                    m["operation_id"] == previous["operation_id"]
                    and m["state"] == "completed"
                    for m in live["arm_moves"]
                )
                np.testing.assert_allclose(
                    readback["after"]["value"],
                    previous["target"],
                    atol=state["resolution_deg"],
                    rtol=0,
                )
            else:
                assert state["net_arm_endpoint"] == "same_endpoint"
            qp = np.concatenate(rejected)
            report.update(
                fault=last["error"]["message"],
                readback=state,
                rejected_rigid=rejected_rigid(live["station_angles_deg"], qp),
                rejected_wrist_clearance_mm=stand_clearance(qp, mount),
            )
            if rejected_check:
                report["rejected_cable_clearance_mm"] = rejected_check(qp, mount)
        if closeout_analysis:
            assert limited
            closeout_analysis(out, live, m, closeout_segments)
        acceptance.save(out / "verified.json", report)
    finally:
        INSTALLATION.reset(token)
        REPLAY_MODEL_DIGEST.reset(replay)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case")
    run(parser.parse_args().case)
