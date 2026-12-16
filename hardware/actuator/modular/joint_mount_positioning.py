"""Replay commissioned pickup tracking and project fixed-base compliance at each endpoint."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from joint_mount_motion import BUILD, RUNS, episode, recover
from kit import EXITS, ROOT, Layout, transform
from load_trial import check_pose, twist
from stiffness import GEAR_K1_NM_RAD, TILT_NM_RAD, layout_baseline
from twin import DT, Twin


def tool_points(layout, radians):
    """Forward kinematics for consecutive rows, expressed in millimetres."""
    frames = np.broadcast_to(np.eye(4), (len(radians), 4, 4))
    angles = iter(radians.T)
    for part, quarter in layout.modules:
        frames = frames @ (transform(roll_z=90 * quarter) @ EXITS[part])
        if part == "joint":
            q = next(angles)
            c, s = np.cos(q)[:, None], np.sin(q)[:, None]
            x, y = frames[:, :, 0].copy(), frames[:, :, 1].copy()
            frames[:, :, 0] = c * x + s * y
            frames[:, :, 1] = -s * x + c * y
    return frames[:, :3, 3] + frames[:, :3, :3] @ layout.work_point_mm


def endpoint(layout, sim, parts, q):
    record = layout_baseline(BUILD / "layout.json", parts, q)
    state = sim.state(q)
    tip = sim.load_point(state) * 1000
    frames, _ = layout.frames(q)
    np.testing.assert_allclose(tip, record["load_point_mm"], atol=1e-8, rtol=0)
    joints = [f for (part, _), f in zip(layout.modules, frames) if part == "joint"]
    jac = np.column_stack(
        [np.cross(f[:3, 2], tip - (f @ EXITS["joint"])[:3, 3]) for f in joints]
    )
    bearings = [
        np.cross(axis, tip - (f[:3, 3] + 133 * f[:3, 2]))
        for f in joints
        for axis in f[:3, :2].T
    ]
    passive = np.array(record["delta_xyz_mm_for_10n_world_xyz"]) / 10
    bearing = np.array(bearings).T @ bearings / (1000 * TILT_NM_RAD)
    gear = jac @ jac.T / (1000 * GEAR_K1_NM_RAD)
    values, directions = np.linalg.eigh(gear + bearing + passive)
    direction = directions[:, -1]
    gravity = -state.qfrc_bias
    displacements = []
    for sign in (-1, 1):
        force = sign * 10 * direction
        windup = twist(gravity + jac.T @ force / 1000) - twist(gravity)
        displacements.append(
            float(np.linalg.norm((passive + bearing) @ force + jac @ windup))
        )
    # Horizontal-axis moments about the fixed base origin. Triangle inequality bounds
    # an arbitrary 10 N force at either axial endpoint and all intermediate contacts.
    weight = sim.model.body_mass.sum() * sim.model.opt.gravity
    gravity_moment = np.linalg.norm(np.cross(state.subtree_com[0], weight)[:2])
    flange = state.site("tcp")
    contacts = (
        flange.xpos + np.array([[0.025], [0.050]]) * flange.xmat.reshape(3, 3)[:, 2]
    )
    return dict(
        k1_bound_mm=float(10 * values[-1]),
        direction_xyz=direction.tolist(),
        signed_piecewise_deflections_mm=displacements,
        contributions_mm={
            k: float(10 * direction @ matrix @ direction)
            for k, matrix in (
                ("gear", gear),
                ("bearing", bearing),
                ("passive", passive),
            )
        },
        gravity_base_bending_nm=float(gravity_moment),
        gravity_and_force_base_bending_bound_nm=float(
            gravity_moment + 10 * max(np.linalg.norm(contacts, axis=1))
        ),
    )


def run(cache):
    layout = Layout.read(BUILD / "layout.json")
    sim = Twin(layout)
    fe = json.loads((ROOT / "generated/stiffness.json").read_bytes())
    for part, digest in fe["step_sha256"].items():
        assert (
            sha256((ROOT / "generated" / f"{part}.step").read_bytes()).hexdigest()
            == digest
        )
    previous = json.loads(
        (BUILD / "dynamic-loads/power/brake-faults/orientation.json").read_bytes()
    )
    rows, errors, episodes = [], [], {}
    out = BUILD / "positioning"
    for label, names in RUNS.items():
        for name in names:
            key = f"{label}-{name}"
            src = episode(label, name)
            receipt = json.loads(src.read_bytes())
            archive = cache / f"{key}.npz"
            if not archive.exists():
                recover(cache, label, name)
            with np.load(archive) as data:
                states, offsets = data["states"], data["offsets"]
                assert str(data["source"]) == sha256(src.read_bytes()).hexdigest()
                assert (
                    data["dt"] == DT
                    and layout.identity == receipt["assembly"]
                    and receipt["passed"]
                )
            assert receipt["screened_states"] == len(states) + 1 and offsets[-1] == len(
                states
            )
            episodes[key] = dict(
                source_sha256=sha256(src.read_bytes()).hexdigest(),
                trace_sha256=sha256(archive.read_bytes()).hexdigest(),
                states=len(states),
            )
            assert episodes[key]["trace_sha256"] == previous[key]["trace_sha256"]
            for move, lo, hi in zip(
                receipt["arm_moves"], offsets[:-1], offsets[1:], strict=True
            ):
                q = states[lo:hi, : layout.axes]
                target = np.radians(move["target"])
                delta = target - q[0]
                duration = max(
                    sim.minimum_sensor_ramp_s,
                    1.25 * max(0.3, 1.5 * max(abs(delta)) / sim.travel_rate_rad_s),
                )
                assert len(q) == 1 + int(np.ceil((duration + 1) / DT))
                u = np.minimum(np.arange(len(q)) * DT / duration, 1)[:, None]
                reference = q[0] + delta * u**3 * (10 - 15 * u + 6 * u * u)
                actual = tool_points(layout, q)
                error = np.linalg.norm(actual - tool_points(layout, reference), axis=1)
                for i in (0, len(q) // 2, -1):
                    state = sim.state(np.degrees(q[i]))
                    np.testing.assert_allclose(
                        actual[i], 1000 * sim.load_point(state), atol=1e-8, rtol=0
                    )
                joint = np.degrees(np.abs(q - reference))
                rows.append(
                    dict(
                        episode=key,
                        operation=move["operation_id"],
                        phase=move["phase"],
                        target_deg=move["target"],
                        path_max_mm=float(error.max()),
                        terminal_mm=float(error[-1]),
                        joint_path_max_deg=joint.max(axis=0).tolist(),
                        joint_terminal_deg=joint[-1].tolist(),
                        elasticity=endpoint(layout, sim, fe["parts"], move["target"]),
                    )
                )
                errors.append(error)
    home = endpoint(layout, sim, fe["parts"], [0.0] * layout.axes)
    peak = max(rows, key=lambda r: r["elasticity"]["k1_bound_mm"])
    check_q = peak["target_deg"]
    check = check_pose(
        layout, layout_baseline(BUILD / "layout.json", fe["parts"], check_q)
    )
    # Independent load trial includes finite-difference Jacobian and manual gravity checks.
    assert (
        max(r["delta_magnitude_mm"] for r in check["loads"])
        <= peak["elasticity"]["k1_bound_mm"] + 1e-9
    )
    err = np.concatenate(errors)
    settled = np.array([r["terminal_mm"] for r in rows])
    poses = [home] + [r["elasticity"] for r in rows]
    result = dict(
        layout=layout.identity,
        work_point_mm=layout.work_point_mm,
        mass_kg=float(sim.model.body_mass.sum()),
        step_s=DT,
        episodes=episodes,
        moves=len(rows),
        states=len(err),
        home=home,
        path_rms_mm=float(np.sqrt(np.mean(err**2))),
        path_max_mm=float(err.max()),
        terminal_p95_mm=float(np.percentile(settled, 95)),
        terminal_max_mm=float(max(settled)),
        joint_path_max_deg=np.max(
            [r["joint_path_max_deg"] for r in rows], axis=0
        ).tolist(),
        joint_terminal_max_deg=np.max(
            [r["joint_terminal_deg"] for r in rows], axis=0
        ).tolist(),
        min_k1_bound_mm=min(p["k1_bound_mm"] for p in poses),
        max_k1_bound_mm=max(p["k1_bound_mm"] for p in poses),
        max_piecewise_mm=max(max(p["signed_piecewise_deflections_mm"]) for p in poses),
        max_gravity_base_bending_nm=max(p["gravity_base_bending_nm"] for p in poses),
        max_gravity_and_force_base_bending_bound_nm=max(
            p["gravity_and_force_base_bending_bound_nm"] for p in poses
        ),
        independent_peak_pose_load_trial=check,
        moves_detail=rows,
    )
    out.mkdir(exist_ok=True)
    (out / "acceptance.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n"
    )
    print(
        json.dumps(
            {
                k: v
                for k, v in result.items()
                if k
                not in ("moves_detail", "independent_peak_pose_load_trial", "episodes")
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "cache", type=Path, help="Directory for reconstructed motion archives"
    )
    run(parser.parse_args().cache)
