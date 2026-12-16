"""Resolve a static seam wrench onto four nominal bolt-circle stations for bench load planning."""

import argparse
import json
from pathlib import Path

import numpy as np

from bearing_trial import directions
from kit import BOLT_R, Layout, ROOT
from twin import Twin

ANGLES = np.deg2rad([45, 135, 225, 315])
XY = BOLT_R / 1000 * np.column_stack((np.cos(ANGLES), np.sin(ANGLES)))


def shares(force, moment, *, radius_m=BOLT_R / 1000):
    """Equal axial and in-plane stiffness, rigid flange, no friction or pilot shear credit."""
    x, y = radius_m * np.array([np.cos(ANGLES), np.sin(ANGLES)])
    r2 = radius_m**2
    loads = np.broadcast_to(force[..., None, :] / 4, (*force.shape[:-1], 4, 3)).copy()
    loads[..., 2] += (moment[..., 0, None] * y - moment[..., 1, None] * x) / (2 * r2)
    loads[..., 0] -= moment[..., 2, None] * y / (4 * r2)
    loads[..., 1] += moment[..., 2, None] * x / (4 * r2)
    return loads


def inspect(arm, pose, radius):
    data = arm.state(pose)
    frames, _ = arm.layout.frames(pose)
    samples = directions() * radius
    offsets = np.concatenate((np.zeros((1, 3)), np.eye(3), samples))
    out = []
    for i in range(1, len(arm.layout.modules)):
        frame = frames[i]
        kind = arm.layout.modules[i][0]
        member = arm.model.body(f"{kind}{i}").id
        rotation = frame[:3, :3]
        center = frame[:3, 3] / 1000
        np.testing.assert_allclose(center, data.xpos[member], atol=1e-8)
        weight = arm.model.body_subtreemass[member] * arm.model.opt.gravity
        loads = weight + offsets
        moment = np.cross(data.subtree_com[member] - center, weight) + np.cross(
            arm.load_point(data) - center, offsets
        )
        local_force, local_moment = loads @ rotation, moment @ rotation
        forces = shares(local_force, local_moment)
        xyz = np.column_stack((XY, np.zeros(4)))
        np.testing.assert_allclose(forces.sum(axis=1), local_force, atol=1e-9)
        np.testing.assert_allclose(
            np.cross(xyz, forces).sum(axis=1), local_moment, atol=1e-9
        )
        station_results = []
        for j in range(4):
            baseline = forces[0, j]
            response = (forces[1:4, j] - baseline).T
            axial = max(0, float(baseline[2] + radius * np.linalg.norm(response[2])))
            shear = np.linalg.norm(baseline[:2]) + radius * np.linalg.norm(
                response[:2], ord=2
            )
            measured = max(0, float(forces[4:, j, 2].max()))
            shear_sample = float(np.linalg.norm(forces[4:, j, :2], axis=1).max())
            assert measured <= axial + 1e-7 and shear_sample <= shear + 1e-7
            station_results.append(
                dict(
                    station=j + 1,
                    separating_bound_n=axial,
                    shear_bound_n=float(shear),
                    sampled_separating_n=measured,
                    sampled_shear_n=shear_sample,
                )
            )
        out.append(
            dict(
                seam=i,
                receiver=kind,
                gravity_force_local_n=local_force[0].tolist(),
                gravity_moment_local_nm=local_moment[0].tolist(),
                stations=station_results,
            )
        )
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    study = {}
    for name in ("planar", "spatial", "six-axis", "pickup-rack"):
        layout = Layout.read(ROOT / "layouts" / (name + ".json"))
        arm = Twin(layout, holding_force_radius_n=10)
        poses = (
            [0] * layout.axes,
            [10 if j % 2 == 0 else -10 for j in range(layout.axes)],
        )
        cases = []
        for pose in poses:
            try:
                arm.screen(arm.held_state(pose), arm.state(pose))
                admission = "pass"
            except ValueError as exc:
                admission = str(exc)
            cases.append(
                dict(
                    pose_deg=pose,
                    static_admission=admission,
                    results=inspect(arm, pose, 10),
                )
            )
        study[name] = dict(assembly=layout.identity, force_radius_n=10, cases=cases)
    args.out.write_text(json.dumps(study, indent=2, allow_nan=False) + "\n")
