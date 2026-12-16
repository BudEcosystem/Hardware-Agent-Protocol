"""Replay the live camera-stand work orders and the independent output-encoder trajectory."""

import argparse
from hashlib import sha256
from datetime import datetime
from pathlib import Path
from dataclasses import asdict
import numpy as np
import mujoco
from joint_mount_chd_recorded_source import recorded_source
from joint_mount_chd_clamp_motion import triggers, velocities
from joint_mount_chd_clamp_pad_verify import stops
from joint_mount_chd_loop_verify import CandidateLayout, candidate_scene

from joint_mount_chd_clamped_microscope import (
    CASE,
    GEOMETRY,
    INSTALLATION,
    LAYOUT,
    PROVENANCE,
    acceptance,
)
from joint_mount_chd_loop_verify import (
    REPLAY_MODEL_DIGEST,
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
from joint_mount_chd_refusal_state import terminal_state
from joint_mount_chd_routed_inspection import RoutedMount, compiled_digest
from joint_mount_chd_swept_cable import BASE, DEST, SELECTED, chain, envelopes
from kit import Layout


def stand_clearance(q, mount):
    angles, idx = np.unique(q[:, 2], return_inverse=True)
    points, radius = envelopes(angles, 20)
    kit = Layout.read(BASE / "layout.json")
    lowest = np.inf
    # Compare the independent replay to the stand in world coordinates.
    # Refine each arc into twenty intervals, with no temporal grouping.
    for start in range(0, len(q), 2048):
        sl = slice(start, start + 2048)
        src = chain(kit, q[sl])["8-fixed"]
        center = (
            points[idx[sl]] @ src[:, :3, :3].transpose(0, 2, 1) + src[:, None, :3, 3]
        )
        offset = center - np.array(
            [mount.stand_x_mm, mount.stand_y_mm, mount.stand_height_mm / 2]
        )
        size = np.array([6.0, 6.0, mount.stand_height_mm / 2])
        dist = np.linalg.norm(np.maximum(0, abs(offset) - size), axis=2)
        lowest = min(lowest, (dist - np.repeat(radius[idx[sl]], 20, axis=1)).min())
    assert lowest > 0
    return float(lowest)


def rejected_rigid(stations, attempt):
    xml, _ = candidate_scene(CandidateLayout.read(LAYOUT), stations)
    model = mujoco.MjModel.from_xml_string(xml)
    state = mujoco.MjData(model)
    stand = model.geom("camera-stand").id
    elements = np.flatnonzero(model.geom_bodyid != 0)
    minimum = 0.50
    witness = None
    for q in attempt:
        state.qpos[:] = q
        mujoco.mj_kinematics(model, state)
        nearby = np.linalg.norm(
            state.geom_xpos[elements] - state.geom_xpos[stand], axis=1
        ) - model.geom_rbound[elements] - model.geom_rbound[stand] <= max(0, minimum)
        for i in elements[nearby]:
            gap = mujoco.mj_geomDistance(model, state, i, stand, 0.50, None)
            if gap < minimum:
                minimum = gap
                witness = dict(
                    rigid_geom=model.geom(i).name, load_deg=np.rad2deg(q).tolist()
                )
    if witness is None:
        raise ValueError("missing stand-to-rigid-body witness")
    return dict(samples=len(attempt), minimum_mm=1000 * minimum, **witness)


def run(name):
    folder = DEST / name
    spec = read(folder / "installation.json")
    data = folder / CASE
    live = read(data / "result.json")
    assert spec["state"] == "acquired" and spec["model_sha256"] == acceptance.CHECKPOINT
    assert spec["capture"]["files"] == acceptance.capture_files(data, 2)
    here = Path(__file__).parent
    sources = {
        p.name: acceptance.digest(recorded_source(folder, p))
        for p in [
            *PROVENANCE,
            GEOMETRY,
            here / "joint_mount_chd_swept_cable.py",
            here / "joint_mount_chd_distal_cable.py",
        ]
    }
    acquisition = here / "joint_mount_chd_routed_inspection.py"
    if name in ("short", "tall"):
        acquisition = DEST / "first-stand-inspection.py"
    elif name in ("cable-strike", "cable-recovery"):
        acquisition = DEST / "adjustable-stand-inspection.py"
    elif name == "pinned-strike":
        acquisition = DEST / "stand-layer-inspection.py"
    sources["joint_mount_chd_routed_inspection.py"] = acceptance.digest(acquisition)
    assert sources == spec["sources"] and spec["route"] == asdict(SELECTED)
    enrolled, pin = rate_enrollment(CASE)
    assert spec["capture"]["enrollment"] == pin
    task = read(enrolled)["cases"][CASE]
    report_ids = set()
    for entry in live["trace"]:
        proof = receipt(entry["reply"])
        ident = proof["result_id"]
        assert (
            ident == entry["result_id"]
            and ident not in report_ids
            and proof["resolved_models"] == [live["model"]]
        )
        assert (
            datetime.fromisoformat(spec["started_at"])
            <= datetime.fromisoformat(entry["reply"]["created_at"])
            <= datetime.fromisoformat(spec["ended_at"])
        )
        report_ids.add(ident)
    assert report_ids
    settings = spec["mount"]
    mount = RoutedMount(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=settings["stand_height_mm"],
        stand_x_mm=settings.get("stand_x_mm", 276.0),
        stand_y_mm=settings.get("stand_y_mm", 500.0),
    )
    assert settings["clocks"] == list(mount.clocks)
    t = INSTALLATION.set(mount)
    replay = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        xml, _ = candidate_scene(
            CandidateLayout.read(LAYOUT), live["station_angles_deg"]
        )
        compiled = mujoco.MjModel.from_xml_string(xml)
        dim = compiled.geom("camera-stand")
        np.testing.assert_allclose(
            compiled.geom_pos[dim.id] * 1000,
            [mount.stand_x_mm, mount.stand_y_mm, mount.stand_height_mm / 2],
        )
        np.testing.assert_allclose(
            compiled.geom_size[dim.id] * 1000, [6, 6, mount.stand_height_mm / 2]
        )
        scene_digest = sha256(xml.encode()).hexdigest()
        stand_layer_match = name in ("pinned-strike", "compiled-strike")
        if stand_layer_match:
            assert (
                settings["built_scenes"]["workcell"] == mount.built_scenes["workcell"]
            )
        compiled.opt.gravity[:] = mount.gravity
        final_pin = compiled_digest(compiled)
        if name == "compiled-strike":
            assert settings["built_scenes"]["compiled_workcell"] == final_pin
        committed = []
        rejected = []

        def observe(move, positions):
            if move["state"] == "completed":
                committed.append(np.deg2rad(positions))
            else:
                rejected.append(np.deg2rad(positions))

        done = live["answer"]["outcome"] == "done"
        with installation(CASE, task):
            assert verify_field(data)["released"]
            check(
                CASE,
                root=folder,
                layout_path=LAYOUT,
                fixed_route=False,
                gravity_m_s2=mount.gravity,
                drive_duty=done,
                per_operation_duty=done,
                observe_positions=observe,
            )
            simulated = counterfactual(data, task, live)
            if done:
                verify_index(data, live, task)
        q = np.concatenate(committed)
        lowest = stand_clearance(q, mount)
        stops_by_delay = {n: [] for n in (0, 20, 80)}
        previous = np.zeros(4)
        for segment in committed:
            v, _ = velocities(segment, previous)
            for tick in triggers(segment, v):
                for delay, paths in stops_by_delay.items():
                    paths.append(stops(segment[tick], v[tick], delay)[0])
            previous = segment[-1]
        stop_checks = {}
        for delay, paths in stops_by_delay.items():
            if paths:
                qs = np.concatenate(paths)
                stop_checks[str(delay)] = dict(
                    triggers=len(paths),
                    samples=len(qs),
                    stand_lower_mm=stand_clearance(qs, mount),
                )
        moves = live["arm_moves"]
        assert len(moves) > 0 and all(m["lease"] for m in moves)
        report = dict(
            outcome=live["answer"]["outcome"],
            model=live["model"],
            reconstructed_workcell_sha256=scene_digest,
            live_stand_layer_digest_checked=stand_layer_match,
            replay_compiled_mechanics_sha256=final_pin,
            live_compiled_mechanics_digest_checked=name == "compiled-strike",
            provider_replies=len(report_ids),
            model_result_ids=sorted(report_ids),
            images=simulated["shutters"],
            operations=len(moves),
            committed_load_states=len(q),
            stand_lower_mm=float(lowest),
            hypothetical_powered_stops=stop_checks,
            runtime_segments=len(settings["cable_checks"]),
            last_phase=moves[-1]["phase"],
            final_dials=live["final_dials"],
        )
        if done:
            assert live["passed"] and not live["fault"] and moves[-1]["phase"] == "park"
            assert all(m["state"] == "completed" for m in moves)
            report.update(
                steps=verify_steps(data, live, require_anchor=True),
                loaded_socket_mm=read(data / "audit.json")[
                    "max_loaded_socket_error_mm"
                ],
                specimen_error_um=live["specimen_check"]["error_um"],
            )
        else:
            end = terminal_state(read(data / "refusal-readback.json"))
            assert (
                moves[-1]["state"] == "failed"
                and end["last_primitive_effect"] == "none"
                and not end["may_have_acted"]
            )
            assert end["net_arm_endpoint"] == "same_endpoint" and all(
                v == 0 for v in live["final_dials"].values()
            )
            report["rejected_rigid"] = rejected_rigid(
                live["station_angles_deg"], np.concatenate(rejected)
            )
            if name == "cable-strike":
                np.savez_compressed(
                    folder / "uncommitted-poses.npz", q=np.concatenate(rejected)
                )
            report.update(fault=moves[-1]["error"]["message"], readback=end)
        acceptance.save(folder / "verified.json", report)
    finally:
        INSTALLATION.reset(t)
        REPLAY_MODEL_DIGEST.reset(replay)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case")
    run(cli.parse_args().case)
