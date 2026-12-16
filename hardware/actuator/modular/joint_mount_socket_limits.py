"""Project the pickup's primitive stiffness into the installed arbor's alignment checks."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from joint_mount_motion import BUILD, RUNS, episode, recover
from joint_mount_positioning import endpoint
from kit import EXITS, ROOT, Layout, transform
from load_trial import twist
from pickup_rack import HEIGHT, RADIUS, radial, world_point
from stiffness import GEAR_K1_NM_RAD, TILT_NM_RAD
from twin import Twin


def skew(v):
    a, b, c = np.moveaxis(v, -1, 0)
    z = np.zeros_like(a)
    return np.stack((z, -c, b, c, z, -a, -b, a, z), axis=-1).reshape(
        (*v.shape[:-1], 3, 3)
    )


def opnorm(a):
    return np.linalg.svd(a, compute_uv=False)[..., 0]


def chain(layout, q, parts):
    """Twist at the flange per world wrench there. Units are mm, N, rad and N·mm."""
    n = len(q)
    pose = np.broadcast_to(np.eye(4), (n, 4, 4))
    joints = iter(q.T)
    frames = []
    for kind, quarter in layout.modules:
        frame = pose @ transform(roll_z=90 * quarter)
        pose = frame @ EXITS[kind]
        frames.append((kind, frame, pose[:, :3, 3]))
        if kind == "joint":
            angle = next(joints)
            spin = Rotation.from_rotvec(
                angle[:, None] * np.array([0, 0, 1])
            ).as_matrix()
            pose = pose.copy()
            pose[:, :3, :3] = pose[:, :3, :3] @ spin
    flange = pose[:, :3, 3]
    compliance = np.zeros((n, 6, 6))
    gears = []
    for kind, frame, exit_point in frames:
        rot = frame[:, :3, :3]
        if kind == "joint":
            for j in range(3):
                axis = rot[:, :, j]
                pivot = exit_point if j == 2 else frame[:, :3, 3] + 133 * rot[:, :, 2]
                jac = np.concatenate((np.cross(axis, flange - pivot), axis), axis=1)
                stiffness = GEAR_K1_NM_RAD if j == 2 else TILT_NM_RAD
                compliance += jac[:, :, None] * jac[:, None, :] / (1000 * stiffness)
                if j == 2:
                    gears.append(jac)
        else:
            relocate = np.zeros_like(compliance)
            relocate[:, :3, :3] = relocate[:, 3:, 3:] = rot
            relocate[:, :3, 3:] = -skew(flange - exit_point) @ rot
            compliance += relocate @ parts[kind] @ relocate.transpose(0, 2, 1)
    return pose, compliance, np.stack(gears, axis=2)


def contact_map(axis, depth):
    wrench = np.empty((len(axis), 6, 3))
    wrench[:, :3] = np.eye(3)
    wrench[:, 3:] = skew(depth * axis)
    return wrench


def gravity_bound(twin):
    # The first three rotary axes are vertical in this arrangement. The fourth
    # has fixed output-subtree eccentricity as it rotates.
    d = twin.state([0] * 4)
    last = twin.output_ids[-1]
    eccentricity = np.linalg.norm(
        np.cross(d.xaxis[-1], d.subtree_com[last] - d.xanchor[-1])
    )
    return np.array(
        [1e-8] * 3 + [9.81 * twin.model.body_subtreemass[last] * eccentricity + 1e-8]
    )


def upper(matrix, axis, couple, axial, transverse, ball):
    """Triangle bound for independent axial, transverse disk, isotropic ball and clutch."""
    along = matrix @ axis[:, :, None]
    side = matrix - along @ axis[:, None, :]
    return (
        axial * np.linalg.norm(along, axis=(-2, -1))
        + transverse * opnorm(side)
        + ball * opnorm(matrix)
        + np.linalg.norm(couple, axis=1)
    )


POLICIES = {
    "2 N any direction": (0, 0, 2),
    "10 N axial plus 1 N side": (10, 1, 0),
    "10 N axial plus 2 N side": (10, 2, 0),
    "10 N axial": (10, 0, 0),
}


def screen(layout, q, parts, ends, station, clutch, neutral_roll, gravity):
    pose, compliance, gears = chain(layout, q, parts)
    axis, origin = pose[:, :3, 2], pose[:, :3, 3]
    assert np.max(np.abs(gears[:, 3:5, :3])) < 1e-12
    moment = np.concatenate((np.zeros_like(axis), 1000 * clutch * axis), axis=1)
    clutch_twist = (compliance @ moment[:, :, None])[:, :, 0]
    base_tilt = np.arctan2(
        np.linalg.norm(np.cross(axis, station), axis=1), axis @ station
    )
    base_roll = np.abs((np.degrees(q[:, -1]) - neutral_roll + 90) % 180 - 90)
    bounds = {name: np.zeros(4) for name in POLICIES}
    for depth in (25.0, 50.0):
        wrench = contact_map(axis, depth)
        response = compliance @ wrench
        joint_map = gears.transpose(0, 2, 1) @ wrench / 1000
        clutch_torque = (
            np.abs((gears.transpose(0, 2, 1) @ moment[:, :, None])[:, :, 0]) / 1000
        )
        for name, (axial, side, ball) in POLICIES.items():

            def bound(matrix, couple):
                return upper(matrix, axis, couple, axial, side, ball)

            projection = (joint_map @ axis[:, :, None])[:, :, 0]
            side_map = joint_map - projection[:, :, None] * axis[:, None, :]
            max_torque = (
                gravity
                + clutch_torque
                + axial * np.abs(projection)
                + side * np.linalg.norm(side_map, axis=2)
                + ball * np.linalg.norm(joint_map, axis=2)
            )
            # K1 is exact in the piecewise model while every total torque stays below 7 N·m.
            rot = bound(response[:, 3:], clutch_twist[:, 3:])
            translation = bound(response[:, :3], clutch_twist[:, :3])
            lateral = np.zeros(len(q))
            for end in ends:
                r = end - origin
                # Derivative of (end - origin) cross axis.
                project = np.concatenate((skew(axis), -skew(r) @ skew(axis)), axis=2)
                nominal = np.linalg.norm(np.cross(r, axis), axis=1)
                # Remainder for applying the predicted rigid translation and finite rotation.
                extra = 0.5 * np.linalg.norm(r, axis=1) * rot**2 + translation * rot
                lateral = np.maximum(
                    lateral,
                    nominal
                    + bound(
                        project @ response,
                        (project @ clutch_twist[:, :, None])[:, :, 0],
                    )
                    + extra,
                )
            tilt = np.degrees(base_tilt + rot)
            # Total rotation bounds incremental roll during the small orientation change.
            roll = np.radians(base_roll) + rot
            combined = lateral + 2.5 * roll
            vals = [lateral.max(), tilt.max(), combined.max(), max_torque.max()]
            bounds[name] = np.maximum(bounds[name], vals)
    return bounds


def witness(layout, twin, q, parts, ends, station, clutch):
    pose, C, J = chain(layout, q[None, :], parts)
    o, axis = pose[0, :3, 3], pose[0, :3, 2]
    gear = J[0]
    state = twin.state(np.degrees(q))
    np.testing.assert_allclose(state.site("tcp").xpos * 1000, o, atol=1e-8, rtol=0)
    np.testing.assert_allclose(
        state.site("tcp").xmat.reshape(3, 3)[:, 2], axis, atol=1e-12
    )
    gravity = -state.qfrc_bias
    tangent = np.cross([0, 0, 1], station)
    force = 10 * tangent
    moment = np.cross(50 * axis, force) + 1000 * clutch * axis
    wrench = np.r_[force, moment]
    added = gear.T @ wrench / 1000
    rotation_correction = (
        twist(gravity + added) - twist(gravity) - added / GEAR_K1_NM_RAD
    )
    delta = C[0] @ wrench + gear @ rotation_correction
    new_axis = Rotation.from_rotvec(delta[3:]).apply(axis)
    lateral = max(
        np.linalg.norm(np.cross(end - o - delta[:3], new_axis)) for end in ends
    )
    return dict(
        force_xyz_n=force.tolist(),
        distance_mm=float(lateral),
        tilt_deg=float(np.degrees(np.arccos(np.clip(new_axis @ station, -1, 1)))),
        max_absolute_loaded_joint_torque_nm=float(max(abs(gravity + added))),
    )


def run(cache, out):
    layout = Layout.read(BUILD / "layout.json")
    twin = Twin(layout)
    gravity = gravity_bound(twin)
    fe = json.loads((ROOT / "generated/stiffness.json").read_bytes())
    for part, digest in fe["step_sha256"].items():
        assert (
            sha256((ROOT / "generated" / f"{part}.step").read_bytes()).hexdigest()
            == digest
        )
    parts = {k: np.array(v[-1]["compliance"]) for k, v in fe["parts"].items()}
    # Verify combined compliance at the original 25 mm reference against the
    # existing finite-element projection and the separately placed bearing centers.
    for q in ([0, 0, 0, 0], [12, 36, 18, 28]):
        pose, C, _ = chain(layout, np.radians([q]), parts)
        W = contact_map(pose[:, :3, 2], 25)[0]
        other = endpoint(layout, twin, fe["parts"], q)
        np.testing.assert_allclose(
            10 * np.linalg.eigvalsh(W.T @ C[0] @ W)[-1],
            other["k1_bound_mm"],
            atol=1e-10,
        )
    enrolled = json.loads((BUILD / "positioning/acceptance.json").read_bytes())[
        "episodes"
    ]
    rows = []
    for label, names in RUNS.items():
        for name in names:
            key = f"{label}-{name}"
            source = episode(label, name)
            receipt = json.loads(source.read_bytes())
            loads = json.loads((BUILD / "dynamic-loads" / f"{key}.json").read_bytes())
            assert (
                sha256(source.read_bytes()).hexdigest()
                == enrolled[key]["source_sha256"]
                == loads["source_sha256"]
            )
            assert receipt["assembly"] == layout.identity and receipt["passed"]
            archive = cache / f"{key}.npz"
            if not archive.exists():
                recover(cache, label, name)
            assert (
                sha256(archive.read_bytes()).hexdigest()
                == enrolled[key]["trace_sha256"]
            )
            with np.load(archive) as data:
                states, offsets = data["states"], data["offsets"]
            for cmd, lo, hi in zip(
                receipt["arm_moves"], offsets[:-1], offsets[1:], strict=True
            ):
                mode, _, knob = cmd["phase"].partition(" ")
                if mode not in ("insert", "turn", "withdraw"):
                    continue
                angle = receipt["station_angles_deg"][knob]
                station = radial(angle)
                ends = [world_point(angle, RADIUS - s, HEIGHT) for s in (0, 18)]
                q = states[lo:hi, :4]
                peak = {p: np.zeros(4) for p in POLICIES}
                for start in range(0, len(q), 2048):
                    vals = screen(
                        layout,
                        q[start : start + 2048],
                        parts,
                        ends,
                        station,
                        loads["clutch_nm"],
                        cmd["target"][-1],
                        gravity,
                    )
                    for p, v in vals.items():
                        peak[p] = np.maximum(peak[p], v)
                policies = {}
                for p, (lat, tilt, flat, torque) in peak.items():
                    policies[p] = dict(
                        lateral_mm=lat,
                        angle_bound_deg=tilt,
                        flat_bound_mm=flat if mode != "turn" else None,
                        joint_torque_bound_nm=torque,
                        within_model=bool(
                            lat <= 0.25
                            and tilt <= 0.25
                            and (mode == "turn" or flat <= 0.28)
                            and torque <= 7
                            and (
                                mode == "turn"
                                or tilt
                                + max(
                                    abs(
                                        (np.degrees(q[:, -1]) - cmd["target"][-1] + 90)
                                        % 180
                                        - 90
                                    )
                                )
                                <= 2
                            )
                        ),
                    )
                i = (
                    0
                    if mode == "withdraw"
                    else (-1 if mode == "insert" else len(q) // 2)
                )
                rows.append(
                    dict(
                        episode=key,
                        operation=cmd["operation_id"],
                        phase=mode,
                        station=knob,
                        states=len(q),
                        policies=policies,
                        transverse_witness=witness(
                            layout, twin, q[i], parts, ends, station, loads["clutch_nm"]
                        ),
                    )
                )
            print(key, flush=True)
    result = dict(
        assembly=layout.identity,
        operations=len(rows),
        states=sum(r["states"] for r in rows),
        policies={},
        ten_n_transverse=dict(
            outside=sum(r["transverse_witness"]["distance_mm"] > 0.25 for r in rows),
            min_mm=min(r["transverse_witness"]["distance_mm"] for r in rows),
            max_mm=max(r["transverse_witness"]["distance_mm"] for r in rows),
        ),
        rows=rows,
    )
    for p in POLICIES:
        values = [r["policies"][p] for r in rows]
        result["policies"][p] = dict(
            within=sum(v["within_model"] for v in values),
            max_lateral_mm=max(v["lateral_mm"] for v in values),
            max_tilt_deg=max(v["angle_bound_deg"] for v in values),
            max_joint_nm=max(v["joint_torque_bound_nm"] for v in values),
            max_flat_mm=max(v["flat_bound_mm"] or 0 for v in values),
        )
    out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cache", type=Path)
    p.add_argument("--out", type=Path, default=BUILD / "positioning/socket-limits.json")
    a = p.parse_args()
    run(a.cache, a.out)
