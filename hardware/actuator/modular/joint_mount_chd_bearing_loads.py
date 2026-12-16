"""Reconstruct simultaneous output-bearing loads during the mounted four-knob trial and stops."""

import csv
import json

import mujoco
import numpy as np

from joint_mount_chd_layout import OUT, CandidateLayout, digest
from twin import build

ROOT = OUT / "bearing-loads"
FOUND = OUT / "foundation"
EP = OUT / "simulation/13000/foundation-home"
CENTERS = (39.60, 88.05, 136.50)
METRICS = (
    "radial_n",
    "positive_axial_n",
    "negative_axial_n",
    "overturning_nm",
    "abs_shaft_moment_nm",
)


def write_rows(path, rows):
    with path.open("w", newline="") as file:
        w = csv.DictWriter(file, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def at_center(w, height_mm):
    """Translate a force-first six-vector from the hinge origin along local +Z."""
    shifted = w.copy()
    z = height_mm * 0.001
    shifted[..., 3] += z * w[..., 1]
    shifted[..., 4] -= z * w[..., 0]
    return shifted


def metrics(w):
    return np.stack(
        (
            np.linalg.norm(w[..., :2], axis=-1),
            np.maximum(w[..., 2], 0),
            np.maximum(-w[..., 2], 0),
            np.linalg.norm(w[..., 3:5], axis=-1),
            abs(w[..., 5]),
        ),
        axis=-1,
    )


def loads(model, q, v, a, external, root_w):
    d = mujoco.MjData(model)
    ids = model.jnt_bodyid
    housing = model.body_parentid[ids]
    assert len(ids) == 4 and np.all(model.body_rootid[ids] == 1)
    # MuJoCo stores internal six-vectors about the root subtree COM, in world axes.
    n = len(q)
    raw = np.empty((n, 5, 6))
    origin = np.empty((n, 3))
    anchors = np.empty((n, 4, 3))
    rotations = np.empty((n, 4, 3, 3))
    for k in range(n):
        d.qpos[:], d.qvel[:], d.qacc[:] = q[k], v[k], a[k]
        mujoco.mj_inverse(model, d)
        mujoco.mj_rnePostConstraint(model, d)
        assert d.ncon == 0
        raw[k, 0] = -d.cfrc_int[1]
        raw[k, 1:] = -d.cfrc_int[ids]
        origin[k] = d.subtree_com[1]
        anchors[k] = d.xanchor
        rotations[k] = d.xmat[housing].reshape(4, 3, 3)
    root = np.c_[raw[:, 0, 3:], raw[:, 0, :3] + np.cross(origin, raw[:, 0, 3:])]
    diff = np.max(abs(root - root_w), axis=0)
    assert max(diff) < 1e-8, diff
    rigid_f = raw[:, 1:, 3:]
    rigid_m = raw[:, 1:, :3] + np.cross(origin[:, None] - anchors, rigid_f)
    tool_f = external[:, None, :3]
    tool_m = external[:, None, 3:] - np.cross(anchors, tool_f)

    def local(world):
        return np.einsum("ntij,nti->ntj", rotations, world)

    rigid = np.concatenate([local(rigid_f), local(rigid_m)], axis=-1)
    net = np.concatenate([local(rigid_f + tool_f), local(rigid_m + tool_m)], axis=-1)
    return net, rigid, anchors, rotations, diff.tolist()


def momentum_check(model, q, v, a, external, expected):
    # Entirely separate from the extracted internal forces. Differentiate linear
    # and angular momentum about a fixed world origin, then transfer the wrench.
    d = mujoco.MjData(model)
    ids = model.jnt_bodyid
    mass = model.body_subtreemass[ids, None]
    h = 5e-5

    def evaluate(t):
        d.qpos[:] = q + t * v + 0.5 * t * t * a
        d.qvel[:] = v + t * a
        mujoco.mj_forward(model, d)
        mujoco.mj_subtreeVel(model, d)
        p = mass * d.subtree_linvel[ids]
        return np.c_[p, d.subtree_angmom[ids] + np.cross(d.subtree_com[ids], p)]

    derivative = (evaluate(h) - evaluate(-h)) / (2 * h)
    evaluate(0)
    weight = mass * model.opt.gravity
    f = weight - derivative[:, :3] + external[:3]
    m = (
        np.cross(d.subtree_com[ids], weight)
        - derivative[:, 3:]
        + external[3:]
        - np.cross(d.xanchor, f)
    )
    rot = d.xmat[model.body_parentid[ids]].reshape(-1, 3, 3)
    actual = np.c_[np.einsum("nij,ni->nj", rot, f), np.einsum("nij,ni->nj", rot, m)]
    return abs(actual - expected)


def run():
    ROOT.mkdir(exist_ok=True)
    history = FOUND / "motion-load-traces.npz"
    source = FOUND / "dynamic-reactions.json"
    info = json.loads(source.read_text())
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    assert (
        info["trace_sha256"] == digest(history) and info["assembly"] == layout.identity
    )
    assert info["episode_sha256"] == digest(EP / "result.json") and info[
        "mechanics_sha256"
    ] == digest(EP / "mechanics.json")
    episode = json.loads((EP / "result.json").read_text())
    assert episode["passed"] and episode["installation_evidence"]["admitted"]
    with np.load(history, allow_pickle=False) as series:
        q, v, a, tool, body, flange, tool_axis = (
            series[k]
            for k in (
                "q_rad",
                "v_rad_s",
                "a_rad_s2",
                "external_at_root",
                "body_reaction",
                "flange_m",
                "tool_axis",
            )
        )
    model = mujoco.MjModel.from_xml_string(build(layout)[0])
    net, rigid, anchors, rotations, root_error = loads(model, q, v, a, tool, body)
    records = info["records"]
    ends = np.cumsum([r["samples"] for r in records])
    starts = np.r_[0, ends[:-1]]
    assert np.array_equal(starts, [r["offset"] for r in records]) and ends[-1] == len(q)
    record_ids = np.repeat(np.arange(len(records)), np.diff(np.r_[0, ends]))
    powered = np.array([r["model"] == "powered stop" for r in records])[record_ids]
    rpm = v * 30 / np.pi
    np.savez_compressed(
        ROOT / "bearing-history.npz",
        hinge_wrench=net,
        q_rad=q,
        speed_rpm=rpm,
        case_index=record_ids,
    )
    fields = ("fx_n", "fy_n", "fz_n", "mx_nm", "my_nm", "mz_nm")
    limb_names = [model.body(int(i)).name for i in model.jnt_bodyid]
    peaks = []
    checked = set()
    for height in CENTERS:
        w = at_center(net, height)
        measured = metrics(w)
        for stopping in (False, True):
            subset = np.flatnonzero(powered == stopping)
            for axis in range(4):
                for j, name in enumerate(METRICS):
                    k = int(subset[np.argmax(measured[subset, axis, j])])
                    rid = int(record_ids[k])
                    r = records[rid]
                    on = r["case"]
                    checked.add(k)
                    row = dict(
                        regime=r["model"],
                        axis=axis + 1,
                        center_z_mm=height,
                        limiting_quantity=name,
                        value=float(measured[k, axis, j]),
                        case_index=rid,
                        operation=on["operation"],
                        phase=r["phase"],
                        trigger_tick=on.get("trigger", ""),
                        delay_ms=on.get("delay_ms", ""),
                        tick=k - int(starts[rid]),
                        trace_index=k,
                        angle_deg=np.degrees(q[k, axis]),
                        speed_rpm=rpm[k, axis],
                    )
                    row.update(zip(fields, w[k, axis], strict=True))
                    row.update(
                        radial_n=measured[k, axis, 0],
                        overturning_nm=measured[k, axis, 3],
                    )
                    peaks.append(row)
    write_rows(ROOT / "coupled-peaks.csv", peaks)
    duty = []
    cycles = []
    dt = info["step_s"]
    for axis in range(4):
        times = []
        turns = []
        for rid, r in enumerate(records):
            if r["model"] != "recorded motion":
                continue
            lo, hi = starts[rid], ends[rid]
            pos = q[lo:hi, axis]
            speed = (abs(rpm[lo : hi - 1, axis]) + abs(rpm[lo + 1 : hi, axis])) / 2
            delta = np.abs(np.diff(pos)) / (2 * np.pi)
            # Case endpoints have zero duration; alternate stop branches do not add operating hours.
            times.append(speed)
            turns.append(delta)
            duty.append(
                dict(
                    axis=axis + 1,
                    operation=r["case"]["operation"],
                    phase=r["phase"],
                    seconds=len(delta) * dt,
                    least_deg=np.degrees(pos.min()),
                    greatest_deg=np.degrees(pos.max()),
                    travel_deg=delta.sum() * 360,
                    peak_abs_rpm=abs(rpm[lo:hi, axis]).max(),
                )
            )
        speed = np.concatenate(times)
        travel = np.concatenate(turns)
        bins = (0, 0.01, 0.1, 1, 2.5, np.inf)
        cycles.append(
            dict(
                axis=axis + 1,
                body=limb_names[axis],
                seconds=len(speed) * dt,
                total_travel_rev=float(travel.sum()),
                bins=[
                    dict(
                        min_rpm=low,
                        max_rpm=high if np.isfinite(high) else None,
                        seconds=float(((speed >= low) & (speed < high)).sum() * dt),
                        travel_rev=float(travel[(speed >= low) & (speed < high)].sum()),
                    )
                    for low, high in zip(bins[:-1], bins[1:])
                ],
            )
        )
    write_rows(ROOT / "operating-duty.csv", duty)
    # A distinct sensitivity case replaces recorded tool and guide loads with an arbitrary
    # 10 N at either tip offset and a free 0.004 Nm couple. Use a triangle-inequality bound.
    bounds = []
    for z in CENTERS:
        b = at_center(rigid, z)
        center = anchors + z * 0.001 * rotations[:, :, :, 2]
        lever = np.maximum(
            *[
                np.linalg.norm((flange + s * tool_axis)[:, None] - center, axis=2)
                for s in (0.025, 0.050)
            ]
        )
        values = np.stack(
            (
                np.linalg.norm(b[:, :, :2], axis=2) + 10,
                abs(b[:, :, 2]) + 10,
                np.linalg.norm(b[:, :, 3:5], axis=2) + 10 * lever + 0.004,
            ),
            axis=2,
        )
        for stop in (False, True):
            val = values[powered == stop].max(axis=0)
            for i, (radial, axial, tilt) in enumerate(val):
                bounds.append(
                    dict(
                        axis=i + 1,
                        center_z_mm=z,
                        regime="powered stop" if stop else "recorded motion",
                        radial_bound_n=radial,
                        abs_axial_bound_n=axial,
                        overturning_bound_nm=tilt,
                    )
                )
    write_rows(ROOT / "arbitrary-tool-bounds.csv", bounds)
    checked.update(np.linspace(0, len(q) - 1, 65, dtype=int))
    err = np.max(
        [
            momentum_check(model, q[k], v[k], a[k], tool[k], net[k])
            for k in sorted(checked)
        ],
        axis=0,
    )
    assert np.max(err) < 2e-5, err
    result = dict(
        assembly=layout.identity,
        centers_mm=CENTERS,
        dt_s=dt,
        samples=len(q),
        cases=len(records),
        moving_shutters=info["matched_shutters"],
        contacts=info["checked_contacts"],
        regimes={
            k: dict(
                cases=sum(r["model"] == k for r in records),
                samples=sum(r["samples"] for r in records if r["model"] == k),
            )
            for k in ("recorded motion", "powered stop")
        },
        maximum_root_error_force_then_moment=root_error,
        verified_momentum_samples=len(checked),
        maximum_momentum_error_by_joint=err.tolist(),
        duty=cycles,
        verified_supplier_capacity=False,
        source_sha256={
            p.name: digest(p)
            for p in (
                history,
                source,
                EP / "result.json",
                EP / "mechanics.json",
                OUT / "simulation/13000/profile.json",
            )
        },
        output_sha256={
            p.name: digest(p)
            for p in (
                ROOT / "bearing-history.npz",
                ROOT / "coupled-peaks.csv",
                ROOT / "operating-duty.csv",
                ROOT / "arbitrary-tool-bounds.csv",
            )
        },
    )
    (ROOT / "acceptance.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
