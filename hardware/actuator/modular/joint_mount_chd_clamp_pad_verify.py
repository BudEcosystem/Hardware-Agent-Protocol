"""Independently bound every foot on replayed motion and stop paths and reconstruct the limiting applied wrench."""

import argparse
from datetime import datetime
from pathlib import Path

import numpy as np
import mujoco
from joint_mount_chd_recorded_source import recorded_source
from joint_mount_chd_clamp_pad_trial import (
    FEET,
    PAD_MAPS,
    MU,
    ANGLE_COUNT,
    ROOT,
    DEST,
    survey,
)
from joint_mount_chd_clamp_motion import (
    InstalledDynamics,
    floor_rotation,
    DT,
    triggers,
    DATA,
    read,
)
from joint_mount_chd_clamped_microscope import (
    CASE,
    INSTALLATION,
    LAYOUT,
    PROVENANCE,
    GEOMETRY,
    acceptance,
    setup,
)
from joint_mount_chd_loop_verify import (
    CandidateLayout,
    REPLAY_MODEL_DIGEST,
    candidate_scene,
    check,
    counterfactual,
    installation,
    rate_enrollment,
    receipt,
    verify_field,
    verify_index,
    verify_steps,
)
from joint_mount_chd_refusal_state import terminal_state


def stops(q, v, delay):
    ramp = max(1, int(np.ceil(abs(v).max() / np.pi / DT)))
    t = np.arange(int(delay / (DT * 1000)) + ramp + 1)[:, None] * DT
    active = np.clip(t - delay / 1000, 0, ramp * DT)
    a = np.where(
        (t >= delay / 1000) & (t < (int(delay / (DT * 1000)) + ramp) * DT),
        -v / (ramp * DT),
        0.0,
    )
    return (
        q + t * v - 0.5 * active**2 * v / (ramp * DT),
        v * (1 - active / (ramp * DT)),
        a,
    )


def support_normals(count, outer):
    a = np.arange(count) * (2 * np.pi / count)
    d = np.column_stack([np.cos(a), np.sin(a)]) / (
        np.cos(np.pi / count) if outer else 1.0
    )
    return np.array([d @ b[:2] / MU - b[2] for b in PAD_MAPS])


def world(root, rotation, q, v, a):
    w, _, flange, axis, _ = root.trace(q, v, a, check_guides=False)
    force = rotation.apply(w[:, :3])
    w = np.column_stack([force, rotation.apply(w[:, 3:]) + np.cross(ROOT, force)])
    f = rotation.apply(flange) + ROOT
    z = rotation.apply(axis)
    return w, np.stack([f + 0.025 * z, f + 0.050 * z], axis=1)


def independent_demands(rows, w, points, rotor, force=30.0, couple=0.504):
    # Evaluate the explicit moment arm cross products for each possible
    # support-plane shear direction. Chunk large arrays to limit memory.
    n = len(w)
    force = np.broadcast_to(force, (n,))
    couple = np.broadcast_to(couple, (n,))
    rows = rows.reshape(-1, 6)
    result = np.empty((n, 4))
    for k in range(0, n, 128):
        sl = slice(k, k + 128)
        levers = rows[None, None, :, :3] + np.cross(
            rows[None, None, :, 3:], points[sl, :, None, :]
        )
        tool = force[sl, None] * np.sqrt(
            np.einsum("ntki,ntki->ntk", levers, levers).max(axis=1)
        )
        moment = (couple[sl, None] + rotor[sl, None]) * np.linalg.norm(
            rows[:, 3:], axis=1
        )
        result[sl] = (
            (w[sl] @ rows.T + moment + tool).reshape(-1, 4, len(rows) // 4).max(axis=2)
        )
    return result


def rotor_moment(v, a):
    return 0.002 * (
        abs(a).sum(1) + sum(abs(v[:, i] * v[:, j]) for i in range(4) for j in range(i))
    )


def attainable(w, points, rotor, pad, force=30.0, couple=0.504):
    rows = support_normals(1440, False)[pad]
    levers = rows[None, :, :3] + np.cross(rows[None, :, 3:], points[:, None, :])
    values = (
        rows @ w
        + force * np.linalg.norm(levers, axis=2)
        + (couple + rotor) * np.linalg.norm(rows[:, 3:], axis=1)
    )
    end, angle = np.unravel_index(values.argmax(), values.shape)
    f = force * levers[end, angle] / np.linalg.norm(levers[end, angle])
    m = (couple + rotor) * rows[angle, 3:] / np.linalg.norm(rows[angle, 3:])
    load = w + np.r_[f, m + np.cross(points[end], f)]
    xy = FEET[pad]
    p = np.column_stack([FEET, np.zeros(4)])
    matrix = np.vstack(
        [
            np.tile(np.eye(3), (1, 4)),
            np.concatenate([np.cross(at, np.eye(3)).T for at in p], axis=1),
        ]
    )
    reactions = np.linalg.lstsq(matrix, -load, rcond=None)[0].reshape(4, 3)
    np.testing.assert_allclose(matrix @ reactions.ravel(), -load, atol=1e-8)
    needed = np.linalg.norm(reactions[pad, :2]) / MU - reactions[pad, 2]
    assert needed + 1e-8 >= values.max()
    return dict(
        pad_xy_m=xy.tolist(),
        required_for_this_wrench_n=float(needed),
        external_force_n=f.tolist(),
        position_from_floor_m=points[end].tolist(),
        additional_couple_nm=m.tolist(),
        applied_floor_wrench=load.tolist(),
        pad_reactions_before_bench_weight_n=reactions.tolist(),
    )


class Audit:
    def __init__(self, xml, gravity, lower, records, guide_zone=False):
        self.root = InstalledDynamics(xml, gravity)
        self.rotation = floor_rotation(gravity)
        self.guide_zone = guide_zone
        self.records = iter(records)
        self.previous = np.zeros(4)
        self.lower = lower
        self.worst = None
        self.error = 0.0
        self.checks = 0
        self.total = 0
        self.maxima = np.full(4, -np.inf)
        self.rows = support_normals(ANGLE_COUNT, True)

    def observe(self, move, positions):
        r = next(self.records)
        q = np.radians(positions)
        assert len(q) == r["samples"]
        v = np.diff(q, axis=0, prepend=self.previous[None, :]) / DT
        self.previous = q[-1]
        a = np.diff(v, axis=0, prepend=np.zeros((1, 4))) / DT
        per_pad = np.full(4, -np.inf)

        def one(label, p, s, acc, trigger):
            nonlocal per_pad
            w, ends = world(self.root, self.rotation, p, s, acc)
            rotor = rotor_moment(s, acc)
            force = np.full(len(p), 30.0)
            couple = np.full(len(p), 0.504)
            if self.guide_zone:
                center = ends[:, 0] + 0.2 * (ends[:, 1] - ends[:, 0]) - ROOT
                local_center = self.rotation.inv().apply(center)
                travel = 2 * np.abs(np.diff(p, axis=0)).sum(1)
                radius = (
                    np.hypot(0.020, 0.006)
                    + 0.003
                    + np.maximum(np.r_[0, travel], np.r_[travel, 0])
                )
                model = self.root.model
                contact = np.zeros(len(p), dtype=bool)
                for station in self.root.arbors:
                    tag = model.geom("guide-" + station).id
                    geo = self.root.data
                    local = (local_center - geo.geom_xpos[tag]) @ geo.geom_xmat[
                        tag
                    ].reshape(3, 3)
                    closest = np.clip(
                        local, -model.geom_size[tag], model.geom_size[tag]
                    )
                    contact |= np.linalg.norm(local - closest, axis=1) <= radius
                force[~contact] = 10.0
                couple[~contact] = 0.004
            demands = independent_demands(self.rows, w, ends, rotor, force, couple)
            per_pad = np.maximum(per_pad, demands.max(0))
            self.total += len(p)
            if label == "motion":
                np.testing.assert_allclose(
                    (self.lower - demands).min(), r["moving_reserve_n"], atol=1e-7
                )
            if (label, trigger) != (r["worst_mode"], r["trigger"]):
                return
            tick = r["limiting_tick"]
            pad = np.where((FEET == r["pad_xy_m"]).all(1))[0].item()
            np.testing.assert_allclose(
                demands[tick, pad], r["required_n"], atol=1e-7, rtol=0
            )
            np.testing.assert_allclose(
                self.lower[pad], r["measured_lower_n"], atol=1e-9
            )
            self.error = max(
                self.error, float(self.root.check(p[tick], s[tick], acc[tick]).max())
            )
            if self.worst is None or r["reserve_n"] < self.worst["reserve_n"]:
                witness = attainable(
                    w[tick], ends[tick], rotor[tick], pad, force[tick], couple[tick]
                )
                self.worst = dict(
                    phase=move["phase"],
                    operation_id=move["operation_id"],
                    **r,
                    force_envelope_n=float(force[tick]),
                    kinematic_state=dict(
                        q_rad=p[tick].tolist(),
                        v_rad_s=s[tick].tolist(),
                        a_rad_s2=acc[tick].tolist(),
                    ),
                    witness=witness,
                )

        one("motion", q, v, a, None)
        for idx in triggers(q, v):
            for delay in (0, 20, 80):
                one(f"stop-{delay}", *stops(q[idx], v[idx], delay), idx)
        np.testing.assert_allclose(per_pad, r["peak_per_pad_n"], atol=1e-7, rtol=0)
        np.testing.assert_allclose(
            min(self.lower - per_pad), r["reserve_n"], atol=1e-7, rtol=0
        )
        assert move["state"] == "failed" or r["reserve_n"] > 0
        self.maxima = np.maximum(self.maxima, per_pad)
        self.checks += 1


def run(name, *, folder=None):
    folder = DEST / name if folder is None else Path(folder)
    data = folder / CASE
    spec = read(folder / "installation.json")
    live = read(data / "result.json")
    assert (
        spec["state"] == "acquired"
        and spec["case"] == CASE
        and spec["model_sha256"] == acceptance.CHECKPOINT
    )
    assert spec["capture"]["files"] == acceptance.capture_files(data, 2)
    here = Path(__file__).parent
    sources = [
        *PROVENANCE,
        GEOMETRY,
        folder / "survey.csv",
        *[
            here / n
            for n in (
                "joint_mount_chd_clamp_motion.py",
                "joint_mount_chd_clamp_floor.py",
                "joint_mount_chd_engaged_stop.py",
                "joint_mount_chd_floor_support.py",
                "joint_mount_chd_clamp_pad_trial.py",
            )
        ],
    ]
    pins = {p.name: acceptance.digest(recorded_source(folder, p)) for p in sources}
    if name == "guide-zone":
        extras = [
            here / "joint_mount_chd_clamp_zone_trial.py",
            here / "joint_mount_chd_clamp_guide_zone.py",
            DATA.parent / "verification.json",
        ]
        pins.update({p.name: acceptance.digest(p) for p in extras})
    if (
        pins["joint_mount_chd_clamp_pad_trial.py"]
        != spec["sources"]["joint_mount_chd_clamp_pad_trial.py"]
    ):
        pins["joint_mount_chd_clamp_pad_trial.py"] = acceptance.digest(
            DEST
            / (
                "localized-pad-trial.py"
                if name == "guide-zone"
                else "uniform-pad-trial.py"
            )
        )
    assert pins == spec["sources"]
    if "floor_load_model" in spec:
        assert spec["floor_load_model"] == (
            "guide-zone" if name == "guide-zone" else "uniform"
        )
    enrolled, pin = rate_enrollment(CASE)
    task = read(enrolled)["cases"][CASE]
    assert spec["capture"]["enrollment"] == pin
    times = [datetime.fromisoformat(spec[k]) for k in ("started_at", "ended_at")]
    ids = set()
    for t in live["trace"]:
        info = receipt(t["reply"])
        uid = info["result_id"]
        assert (
            uid == t["result_id"]
            and uid not in ids
            and info["resolved_models"] == [live["model"]]
        )
        assert times[0] <= datetime.fromisoformat(t["reply"]["created_at"]) <= times[1]
        ids.add(uid)
    assert ids
    mount = setup(True)
    token = INSTALLATION.set(mount)
    replay = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        xml, _ = candidate_scene(
            CandidateLayout.read(LAYOUT), live["station_angles_deg"]
        )
        assert (
            mount.built_scenes["workcell"] == spec["mount"]["built_scenes"]["workcell"]
        )
        audit = Audit(
            xml,
            mount.gravity,
            survey(folder / "survey.csv"),
            spec["mount"]["evaluated_segments"],
            guide_zone=name == "guide-zone",
        )
        moves = live["arm_moves"]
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
                observe_positions=audit.observe,
            )
            images = counterfactual(data, task, live)
            if done:
                verify_index(data, live, task)
        assert next(audit.records, None) is None and audit.error < 1e-5
        assert all(m["lease"] for m in moves)
        report = dict(
            work_order=name,
            outcome=live["answer"]["outcome"],
            replies=len(ids),
            operations=len(moves),
            verified_segments=audit.checks,
            verified_motion_and_stop_samples=audit.total,
            maximum_momentum_check_error=audit.error,
            peak_pad_demand_n=audit.maxima.tolist(),
            worst=audit.worst,
            images=images["shutters"],
            max_loaded_socket_error_mm=read(data / "audit.json")[
                "max_loaded_socket_error_mm"
            ],
            moving_frames=read(data / "audit.json")["matched_moving_exposures"],
            last_phase=moves[-1]["phase"],
        )
        if done:
            assert (
                all(m["state"] == "completed" for m in moves)
                and moves[-1]["phase"] == "park"
                and live["passed"]
                and not live["fault"]
                and audit.worst["reserve_n"] > 0
            )
            report.update(
                steps=verify_steps(data, live, require_anchor=True),
                specimen_error_um=live["specimen_check"]["error_um"],
            )
        else:
            assert (
                moves[-1]["state"] == "failed"
                and moves[-1]["effect"] == "none"
                and not moves[-1]["error"]["mayHaveActed"]
            )
            assert (
                audit.worst["reserve_n"] <= 0
                and "Bench pad" in moves[-1]["error"]["message"]
            )
            report["independent_wrench_exceeds_lower_preload"] = bool(
                audit.worst["witness"]["required_for_this_wrench_n"]
                > audit.worst["measured_lower_n"]
            )
            report["reconciled"] = terminal_state(read(data / "refusal-readback.json"))
        acceptance.save(folder / "verified.json", report)
    finally:
        INSTALLATION.reset(token)
        REPLAY_MODEL_DIGEST.reset(replay)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", choices=["balanced", "diagonal", "releveled", "guide-zone"])
    run(p.parse_args().case)
