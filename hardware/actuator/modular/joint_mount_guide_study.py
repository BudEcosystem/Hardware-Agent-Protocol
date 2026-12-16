"""Trace engagement, contact forces and registration against the four installed arbors."""

from argparse import ArgumentParser
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

import numpy as np

from joint_mount_guide_contact import Guide, pose_input, solve
from joint_mount_motion import BUILD, RUNS, episode
from kit import Layout, ROOT, transform
from pickup_dimensions import LINK_SPAN, SEATED_HALF, HEIGHT, LENGTH
from pickup_rack import radial, target
from twin import Twin

OUT = BUILD / "positioning/station-guide"


def summarize(s):
    near = s["nose"] >= -20
    r = np.linalg.norm(s["radial_n"], axis=1)
    return dict(
        samples=len(r),
        near=int(np.sum(near)),
        max_lateral_mm=float(np.max(s["lateral_mm"][near], initial=0)),
        max_tilt_deg=float(np.max(s["tilt_deg"][near], initial=0)),
        peak_radial_n=float(r.max()),
        peak_axial_drag_n=float(max(abs(s["axial_n"]))),
        peak_drag_nm=float(max(abs(s["drag_nmm"])) / 1000),
        free_entry_margin_mm=float(min(s["free_capture_margin_mm"])),
        peak_residual_n=float(max(s["residual_n"])),
    )


def data():
    layout = Layout.read(BUILD / "layout.json")
    fe = json.loads((ROOT / "generated/stiffness.json").read_bytes())
    for k, d in fe["step_sha256"].items():
        assert (
            sha256((ROOT / "generated" / (k + ".step")).read_bytes()).hexdigest() == d
        )
    return (
        layout,
        Twin(layout),
        {k: np.array(v[-1]["compliance"]) for k, v in fe["parts"].items()},
    )


def local_curve(angle, withdrawals, roll=0):
    half = np.arccos(np.cos(np.radians(SEATED_HALF)) - withdrawals / (2 * LINK_SPAN))
    return np.column_stack(
        (
            np.radians(angle) - half,
            2 * half,
            half,
            np.broadcast_to(np.radians(roll), len(half)),
        )
    )


def envelope():
    layout, twin, parts = data()
    motion = np.linspace(25, 0, 101)
    rows = []
    paths = []
    cases = {}
    # Due to planar symmetry this full direction sweep uses the focus station.
    angle = 80
    q = local_curve(angle, motion)
    inp = pose_input(layout, parts, q, twin)
    for xyz in product((-1, 0, 1), repeat=3):
        v = np.array(xyz, dtype=float)
        if not v.any():
            continue
        v *= 10 / np.linalg.norm(v)
        for slide in (1, -1):
            r = solve(*inp, radial(angle), v, 0.004, Guide(), slide=slide)
            rows.append(dict(force_n=v.tolist(), slide=slide, **summarize(r)))
    for name, guide in (
        ("reference", Guide()),
        ("soft_25", Guide(stiffness_n_mm=25)),
        ("soft_50", Guide(stiffness_n_mm=50)),
        ("offset_0.10", Guide(center_yz_mm=(0.10, 0))),
        ("offset_0.20", Guide(center_yz_mm=(0.20, 0))),
        ("wear_0.16", Guide(radial_gap_mm=0.16)),
        ("friction_0.35", Guide(friction=0.35)),
    ):
        r = solve(*inp, radial(angle), [0, 10, 0], 0.004, guide)
        cases[name] = summarize(r)
        if name == "reference":
            _, zero = layout.frames(target(angle, seated=True, roll=0))
            P = transform(x=-LENGTH, z=HEIGHT, pitch=90) @ np.linalg.inv(zero)
            basis = np.array([np.cross([0, 0, 1], radial(angle)), [0.0, 0.0, 1.0]])
            for i in range(len(q)):
                T = np.eye(4)
                T[:3, :3] = r["R"][i]
                T[:3, 3] = r["x"][i]
                paths.append(
                    dict(
                        withdrawal_mm=float(motion[i]),
                        nose_mm=float(r["nose"][i]),
                        lateral_mm=float(r["lateral_mm"][i]),
                        tool_to_station=(P @ T).tolist(),
                        support_offset_cad_mm=(
                            P[:3, :3] @ (r["support_displacement_mm"][i] @ basis)
                        ).tolist(),
                        guide_radial_n=float(np.linalg.norm(r["radial_n"][i])),
                        axial_drag_n=float(r["axial_n"][i]),
                    )
                )
    # An excessive approach error can miss the lead before a spring reaction is possible.
    data_offset = solve(
        *(a[:1] for a in inp),
        radial(angle),
        [0, 10, 0],
        0.004,
        Guide(center_yz_mm=(-1.0, 0)),
    )
    cases["inlet_miss"] = summarize(data_offset)
    assert cases["inlet_miss"]["free_entry_margin_mm"] < 0
    assert (
        cases["reference"]["max_lateral_mm"] < 0.25
        and cases["soft_25"]["max_lateral_mm"] > 0.25
    )
    (OUT / "directions-and-faults.json").write_text(
        json.dumps(dict(directions=rows, faults=cases), indent=2) + "\n"
    )
    (OUT / "approach.json").write_text(json.dumps(paths, indent=2) + "\n")
    print(cases, flush=True)


def tolerance_study():
    layout, twin, parts = data()
    motion = np.linspace(25, 0, 101)
    angle = 80
    directions = np.array(
        [d for d in product((-1, 0, 1), repeat=3) if any(d)], dtype=float
    )
    directions *= 10 / np.linalg.norm(directions, axis=1)[:, None]
    q = np.tile(local_curve(angle, motion), (len(directions), 1))
    force = np.repeat(directions, len(motion), axis=0)
    inp = pose_input(layout, parts, q, twin)
    rows = []
    for theta in np.arange(0, 360, 45):
        center = 0.05 * np.array([np.cos(np.radians(theta)), np.sin(np.radians(theta))])
        for stiffness in (50, 100):
            guide = Guide(
                stiffness_n_mm=stiffness,
                center_yz_mm=tuple(center),
                radial_gap_mm=0.06,
                friction=0.30,
            )
            for slide in (-1, 1):
                r = solve(*inp, radial(angle), force, 0.004, guide, slide=slide)
                rows.append(
                    dict(
                        k_n_mm=stiffness,
                        center_mm=center.tolist(),
                        slide=slide,
                        **summarize(r),
                    )
                )
    (OUT / "combined-tolerances.json").write_text(
        json.dumps(
            dict(
                force_directions=directions.tolist(),
                stroke_poses=len(motion),
                friction=0.30,
                radial_gap_mm=0.06,
                rows=rows,
            ),
            indent=2,
        )
        + "\n"
    )
    for k in (50, 100):
        print(k, max(r["max_lateral_mm"] for r in rows if r["k_n_mm"] == k), flush=True)


def campaign(cache):
    layout, twin, parts = data()
    enrolled = json.loads((BUILD / "positioning/acceptance.json").read_bytes())[
        "episodes"
    ]
    rows = []
    for label, names in RUNS.items():
        for name in names:
            key = f"{label}-{name}"
            src = episode(label, name)
            archive = cache / f"{key}.npz"
            assert (
                sha256(src.read_bytes()).hexdigest() == enrolled[key]["source_sha256"]
            )
            assert (
                sha256(archive.read_bytes()).hexdigest()
                == enrolled[key]["trace_sha256"]
            )
            rec = json.loads(src.read_bytes())
            assert rec["assembly"] == layout.identity
            with np.load(archive) as d:
                states, offsets = d["states"], d["offsets"]
            for cmd, lo, hi in zip(
                rec["arm_moves"], offsets[:-1], offsets[1:], strict=True
            ):
                mode, _, knob = cmd["phase"].partition(" ")
                if mode not in ("turn", "insert", "withdraw"):
                    continue
                q = states[lo:hi, :4]
                inp = pose_input(layout, parts, q, twin)
                angle = rec["station_angles_deg"][knob]
                spin = int(np.sign(q[-1, -1] - q[0, -1])) if mode == "turn" else 0
                slide = {"turn": 0, "insert": 1, "withdraw": -1}[mode]
                s = solve(
                    *inp,
                    radial(angle),
                    [0, 10, 0],
                    0.004,
                    Guide(),
                    slide=slide,
                    spin=spin,
                )
                _, zero = layout.frames(target(angle, seated=True, roll=0))
                phase = np.abs(
                    (
                        np.degrees(
                            np.arctan2(
                                s["R"][:, :, 0] @ zero[:3, 1],
                                s["R"][:, :, 0] @ zero[:3, 0],
                            )
                        )
                        - cmd["target"][-1]
                        + 90
                    )
                    % 180
                    - 90
                )
                near = s["nose"] >= -20
                row = summarize(s)
                row.update(
                    motor_peak_nm=np.max(
                        np.abs(states[lo:hi, 12:16] - s["external_joint_nm"]), axis=0
                    ).tolist(),
                    episode=key,
                    operation=cmd["operation_id"],
                    phase=mode,
                    station=knob,
                    flat_sum_mm=float(
                        max(s["lateral_mm"][near] + 2.5 * np.radians(phase[near]))
                    )
                    if mode != "turn"
                    else None,
                )
                row["aligned"] = bool(
                    row["near"]
                    and row["max_lateral_mm"] <= 0.25
                    and row["max_tilt_deg"] <= 0.25
                    and (
                        mode == "turn"
                        or (max(phase[near]) <= 2 and row["flat_sum_mm"] <= 0.28)
                    )
                    and row["free_entry_margin_mm"] > 0
                )
                rows.append(row)
            print(key, len(rows), flush=True)
    (OUT / "enrolled-motion.json").write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path)
    p.add_argument("--combined", action="store_true")
    a = p.parse_args()
    if a.combined:
        tolerance_study()
    elif a.cache:
        campaign(a.cache)
    else:
        envelope()
