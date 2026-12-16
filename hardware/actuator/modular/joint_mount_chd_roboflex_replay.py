"""Reconstruct the new live command trajectory and compare all span twists, including delayed stops."""

import json
from pathlib import Path
import numpy as np
from joint_mount_chd_roboflex import (
    ROOT,
    MIDDLE,
    SELECTED,
    DEST,
    OD,
    DEFAULT_RADIUS,
    geometry,
    screen,
)
from joint_mount_chd_roboflex_trial import CASE, CatalogMount, INSTALLATION, acceptance
from joint_mount_chd_loop_verify import (
    REPLAY_MODEL_DIGEST,
    check,
    installation,
    rate_enrollment,
)
from joint_mount_chd_clamp_motion import velocities, triggers
from joint_mount_chd_clamp_pad_verify import stops
from joint_mount_chd_clamped_microscope import LAYOUT


def run(folder):
    mount = CatalogMount(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=35,
    )
    captured = []
    stop_q = {d: [] for d in (0, 20, 80)}
    prev = np.zeros(4)

    def observe(move, degrees):
        nonlocal prev
        assert move["state"] == "completed"
        q = np.deg2rad(degrees)
        captured.append(q)
        v, _ = velocities(q, prev)
        for i in triggers(q, v):
            for delay, poses in stop_q.items():
                poses.append(stops(q[i], v[i], delay)[0])
        prev = q[-1]

    token = INSTALLATION.set(mount)
    model_pin = REPLAY_MODEL_DIGEST.set(acceptance.CHECKPOINT)
    try:
        enrolled, _ = rate_enrollment(CASE)
        task = json.loads(enrolled.read_bytes())["cases"][CASE]
        with installation(CASE, task):
            check(
                CASE,
                root=folder,
                layout_path=LAYOUT,
                fixed_route=False,
                gravity_m_s2=mount.gravity,
                drive_duty=True,
                per_operation_duty=True,
                observe_positions=observe,
            )
    finally:
        INSTALLATION.reset(token)
        REPLAY_MODEL_DIGEST.reset(model_pin)
    q = np.concatenate([*captured, *(np.concatenate(x) for x in stop_q.values())])
    rows = []
    for j, leads in enumerate([ROOT, MIDDLE, [SELECTED]]):
        angles = np.unique(q[:, j])
        for lead in leads:
            row = screen(j, lead, angles)
            radius = DEFAULT_RADIUS
            for chunk in np.array_split(angles, max(1, (len(angles) + 11999) // 12000)):
                *_, a, b = geometry(j, lead, chunk)
                radius = min(radius, a[0].min(), b[0].min())
            row["minimum_centerline_radius_mm"] = float(radius)
            assert radius - OD / 2 > 7.5 * OD and row["peak_average_deg_m"] < 360
            rows.append(row)
    summary = dict(
        committed_ticks=sum(map(len, captured)),
        trajectory_segments=len(captured),
        stop_ticks_by_delay_ms={d: sum(map(len, p)) for d, p in stop_q.items()},
        model_receipt_sha256=acceptance.digest(folder / CASE / "result.json"),
        spans=rows,
    )
    (folder / "cable-motion-replay.json").write_text(
        json.dumps(summary, indent=2) + "\n"
    )


if __name__ == "__main__":
    run(DEST / "bright")
