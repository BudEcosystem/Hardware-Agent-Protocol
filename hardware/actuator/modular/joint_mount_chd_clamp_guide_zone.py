"""Localize the additional guide force to the dressed microscope's physical guide envelopes."""

import numpy as np
import mujoco
from joint_mount_chd_clamp_motion import (
    CASE,
    DATA,
    DEST,
    LAYOUT,
    CandidateLayout,
    candidate_scene,
    floor_rotation,
    read,
    setup,
    INSTALLATION,
    acceptance,
)
from joint_mount_chd_clamp_bench import BenchLoads
from joint_mount_chd_clamp_floor import HALF, ROOT


def candidates(points, axes, centers, frames, padding):
    # Sphere contains the complete 10..50 mm stem and journal, including its maximum radius.
    center = points + 0.030 * axes
    sphere = np.hypot(0.020, 0.006)
    local = np.einsum("nki,kij->nkj", center[:, None, :] - centers, frames)
    distance = (
        np.linalg.norm(
            np.maximum(abs(local) - np.array([0.015, 0.024, 0.017]), 0), axis=2
        )
        - sphere
    )
    return np.min(distance, axis=1) <= padding


def run():
    live = read(DATA / "result.json")
    mount = setup(True)
    token = INSTALLATION.set(mount)
    try:
        xml, _ = candidate_scene(
            CandidateLayout.read(LAYOUT), live["station_angles_deg"]
        )
    finally:
        INSTALLATION.reset(token)
    m = mujoco.MjModel.from_xml_string(xml)
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    station_ids = [m.geom("guide-" + s).id for s in live["station_angles_deg"]]
    rot = floor_rotation(mount.gravity)
    centers = rot.apply(d.geom_xpos[station_ids])
    frames = rot.as_matrix() @ d.geom_xmat[station_ids].reshape(-1, 3, 3)
    np.testing.assert_allclose(
        m.geom_size[station_ids], np.tile([0.015, 0.024, 0.017], (4, 1))
    )
    rec = read(DEST / "records.json")["segments"]
    with np.load(DEST / "traces.npz") as archive:
        arrays = {k: archive[k] for k in archive}
    n = len(arrays["q"])
    margin = np.full(n, 0.003)
    # For each inter-sample portion of the reconstructed joint trajectory,
    # even the faster endpoint is bounded by 2 m times total angular travel.
    # The earlier compiled ancestor radius was checked on this same arm.
    earlier = read(DATA.parent / "verification.json")["clearance"][
        "link_radius_bound_m"
    ]
    assert earlier < 2
    for r in rec:
        s = r["offset"]
        e = s + r["samples"]
        travel = 2 * np.abs(np.diff(arrays["q"][s:e], axis=0)).sum(axis=1)
        margin[s:e] += np.maximum(np.r_[0, travel], np.r_[travel, 0])
    mask = candidates(arrays["flange"], arrays["axis"], centers, frames, margin)
    assert mask[np.linalg.norm(arrays["tool"], axis=1) > 1e-8].all()
    # Cross-check every classification transition and fixed-seed interior cases
    # against independent native solid distances for both tool sections.
    rng = np.random.default_rng(20261204)
    ids = np.unique(
        np.r_[
            np.where(np.diff(mask))[0],
            np.where(np.diff(mask))[0] + 1,
            rng.integers(0, n, 800),
        ]
    )
    smallest = np.inf
    for i in ids[~mask[ids]]:
        d.qpos[:] = arrays["q"][i]
        mujoco.mj_kinematics(m, d)
        gap = min(
            mujoco.mj_geomDistance(m, d, m.geom(name).id, j, 0.20, None)
            for name in ("tool-mouth", "tool-stem")
            for j in station_ids
        )
        assert gap >= margin[i] - 1e-8
        smallest = min(smallest, gap)
    rows = {}
    all_witness = read(DEST / "floor-study.json")["rows"]
    for mode in ("inspection", "stop-0", "stop-20", "stop-80"):
        groups = {}
        subset = BenchLoads(rec, arrays, mode, rotor=True)
        for tag, chosen in (
            ("near", mask[subset.original_ticks]),
            ("clear", ~mask[subset.original_ticks]),
        ):
            # Reduce contiguous runs to records so the reported source tick still points
            # to the actual movement and stop rather than a compressed boolean mask.
            runs = []
            for s in subset.records:
                start = s["offset"]
                active = chosen[start : start + s["samples"]]
                transitions = np.flatnonzero(np.diff(np.r_[False, active, False]))
                for a, b in transitions.reshape(-1, 2):
                    runs.append(
                        dict(
                            s,
                            offset=int(subset.original_ticks[start + a]),
                            samples=int(b - a),
                            first_local_tick=int(a),
                        )
                    )
            sample = BenchLoads(runs, arrays, mode, rotor=True)
            groups[tag] = sample.assessment(
                30 if tag == "near" else 10, 0.504 if tag == "near" else 0.004
            )
        rows[mode] = dict(
            near_samples=int(mask[subset.original_ticks].sum()),
            total_samples=len(subset.original_ticks),
            lower_kg=max(v["no_slip_lower_kg"] for v in groups.values()),
            sufficient_kg=max(v["no_slip"]["min_bench_kg"] for v in groups.values()),
            per_foot_demand_n=np.max(
                [x["per_foot_demand_n"] for x in groups.values()], axis=0
            ).tolist(),
            universal_witness_near=bool(
                mask[all_witness[mode + "-30N"]["witness_record"]["absolute_tick"]]
            ),
            groups=groups,
        )
    large = read(DEST / "diagonal/verified.json")["worst"]
    r = next(
        r
        for r in rec
        if r["operation_index"] == 1
        and r["segment_kind"] == large["kind"]
        and r["mode"] == large["worst_mode"]
        and r.get("trigger_tick") == large["trigger"]
    )
    i = r["offset"] + large["limiting_tick"]
    np.testing.assert_allclose(
        arrays["q"][i], large["kinematic_state"]["q_rad"], atol=1e-8
    )
    d.qpos[:] = arrays["q"][i]
    mujoco.mj_kinematics(m, d)
    gap = min(
        mujoco.mj_geomDistance(m, d, m.geom(name).id, j, 2.0, None)
        for name in ("tool-mouth", "tool-stem")
        for j in station_ids
    )
    result = dict(
        samples=n,
        model_pad_mm=3,
        maximum_angular_sweep_allowance_mm=float((margin.max() - 0.003) * 1000),
        crosschecked_clear_samples=int((~mask[ids]).sum()),
        smallest_native_crosscheck_gap_mm=float(smallest * 1000),
        refusal_sample=dict(
            archive_tick=i,
            native_tool_to_guide_mm=gap * 1000,
            possible_guide_contact=bool(mask[i]),
        ),
        rows=rows,
    )
    acceptance.save(DEST / "guide-zones.json", result)


if __name__ == "__main__":
    run()
