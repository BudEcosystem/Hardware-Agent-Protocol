"""Transmit the verified off-axis guide/contact wrench through four bearings and the frame."""

import json

import mujoco
import numpy as np

from joint_mount_chd_bearing_loads import at_center, loads, momentum_check, write_rows
from joint_mount_chd_force_direction import (
    DIRECTORY,
    FOLDER,
    TRACE,
    OUT,
    CandidateLayout,
    inputs,
    digest,
)
from joint_mount_chd_force_live import parameters
from joint_mount_chd_foundation_dynamics import groups, reactions, GROUP
from joint_mount_guide_contact import Guide, solve
from pickup_dimensions import RADIUS, HEIGHT
from pickup_guide_geometry import ENTRY
from twin import DT, build


def run():
    terms, force, _ = parameters()
    qualified = json.loads((DIRECTORY / "remounted-directions.json").read_text())
    k = qualified["bearing_nm_rad"]
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    model = mujoco.MjModel.from_xml_string(build(layout)[0])
    center_mm = layout.mount_properties["simulated_motor"]["bearing_z_mm"]
    source = json.loads((FOLDER / "dynamic-reactions.json").read_text())["records"]
    rows = []
    joints = []
    bolts = []
    signed_history = []
    with np.load(TRACE) as f:
        history = {s: f[s] for s in ("v_rad_s", "a_rad_s2", "body_reaction")}
    for op, q, (axis, pose, C, J), _ in inputs(k):
        r = next(
            r
            for r in source
            if r["model"] == "recorded motion" and r["case"]["operation"] == op
        )
        win = slice(r["offset"], r["offset"] + r["samples"])
        v, a, body = (history[n][win] for n in ("v_rad_s", "a_rad_s2", "body_reaction"))
        origin = axis * RADIUS + [0, 0, HEIGHT]
        near = (pose[:, :3, 3] - origin + 50 * pose[:, :3, 2]) @ axis >= ENTRY - 1
        g = solve(
            pose[near],
            C[near],
            J[near],
            np.zeros((sum(near), 4)),
            axis,
            force,
            0.004,
            Guide(
                compliance_yz_mm_n=terms,
                radial_gap_mm=0.06,
                friction=0.30,
                center_yz_mm=(0.05, 0),
            ),
            nonlinear_reference_gear=False,
        )
        resultant = np.linalg.norm(g["radial_n"], axis=1)
        ref = next(
            r
            for r in qualified["cases"]
            if r["operation"] == op
            and r["group"] == "grid"
            and np.allclose(r["force_n"], force)
        )
        np.testing.assert_allclose(
            resultant.max(), ref["peak_guide_radial_n"], atol=1e-8, rtol=0
        )
        ext = np.zeros((len(q), 6))
        contact = g["flange_wrench_n_nmm"]
        ext[near, :3] = contact[:, :3]
        ext[near, 3:] = (
            contact[:, 3:] + np.cross(pose[near, :3, 3], contact[:, :3])
        ) / 1000
        net, _, _, _, err = loads(model, q, v, a, ext, body)
        bearing = at_center(net, center_mm)
        witnesses = {int(np.flatnonzero(near)[resultant.argmax()]), 0, len(q) - 1}
        for j in range(4):
            w = bearing[:, j]
            samples = []
            for tick, (fx, fy, fz, mx, my, mz) in enumerate(w):
                samples.append(
                    dict(
                        operation=op,
                        axis=j + 1,
                        tick=tick,
                        stroke_s=tick * DT,
                        angle_deg=np.rad2deg(q[tick, j]),
                        speed_deg_s=np.rad2deg(v[tick, j]),
                        fx_n=fx,
                        fy_n=fy,
                        fz_n=fz,
                        mx_nm=mx,
                        my_nm=my,
                        mz_nm=mz,
                    )
                )
            signed_history.extend(samples)
            for label, value in (
                ("overturning", np.linalg.norm(w[:, 3:5], axis=1)),
                ("radial", np.linalg.norm(w[:, :2], axis=1)),
                ("axial", abs(w[:, 2])),
                ("shaft", abs(w[:, 5])),
            ):
                i = int(value.argmax())
                witnesses.add(i)
                joints.append(
                    dict(
                        **samples[i],
                        limiting=label,
                        fr_n=np.linalg.norm(w[i, :2]),
                        overturning_nm=np.linalg.norm(w[i, 3:5]),
                        shaft_nm=w[i, 5],
                    )
                )
        for name, group in zip(GROUP, groups(), strict=True):
            axial, shear = reactions(group, body + ext)
            preload = axial + shear / 0.2
            i, b = np.unravel_index(preload.argmax(), preload.shape)
            bolts.append(
                dict(
                    operation=op,
                    group=name,
                    tick=int(i),
                    bolt_index=int(b),
                    axial_n=axial[i, b],
                    shear_n=shear[i, b],
                    retained_preload_n=preload[i, b],
                )
            )
            witnesses.add(int(i))
        independent = np.max(
            [
                momentum_check(model, q[i], v[i], a[i], ext[i], net[i])
                for i in witnesses
            ],
            axis=(0, 1),
        )
        assert max(independent) < 1e-6
        rows.append(
            dict(
                operation=op,
                samples=len(q),
                guide_samples=int(sum(near)),
                peak_radial_n=resultant.max(),
                root_closure_si=err,
                independent_witness_ticks=len(witnesses),
                momentum_error_si=independent.tolist(),
            )
        )
    write_rows(DIRECTORY / "signed-bearing-history.csv", signed_history)
    write_rows(DIRECTORY / "bearing-witnesses.csv", joints)
    write_rows(DIRECTORY / "mount-witnesses.csv", bolts)
    (DIRECTORY / "coupled-loads.json").write_text(
        json.dumps(
            dict(
                orientation_witness_sha256=digest(
                    DIRECTORY / "remounted-directions.json"
                ),
                trace_sha256=digest(TRACE),
                bearing_reference_z_mm=center_mm,
                sample_interval_s=DT,
                signed_history_sha256=digest(DIRECTORY / "signed-bearing-history.csv"),
                wrench_frame="rotating subtree on stationary housing, at bearing center along housing +Z from hinge",
                signed_history_rows=len(signed_history),
                friction_assumption=0.2,
                operations=rows,
                bearing_witnesses_sha256=digest(DIRECTORY / "bearing-witnesses.csv"),
                mount_witnesses_sha256=digest(DIRECTORY / "mount-witnesses.csv"),
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
