"""Static floor reactions at committed microscope endpoints for the fitted CHD arm."""

import argparse

import mujoco
import numpy as np
from scipy.spatial.transform import Rotation
from joint_mount_chd_clamped_microscope import (
    CASE,
    INSTALLATION,
    LAYOUT,
    OUT,
    acceptance,
    setup,
)
from joint_mount_chd_floor_support import floor_maps
from joint_mount_chd_loop_verify import CandidateLayout, candidate_scene, read

HALF = (0.45, 0.35)
ROOT = np.array([0.15, 0, 0.8])
G = 9.81


def evaluate(case):
    folder = OUT / case / CASE
    live, mech = [read(folder / name) for name in ("result.json", "mechanics.json")]
    mount = setup(case == "paired-light")
    token = INSTALLATION.set(mount)
    try:
        layout = CandidateLayout.read(LAYOUT)
        xml, _ = candidate_scene(layout, live["station_angles_deg"])
    finally:
        INSTALLATION.reset(token)
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    g = np.asarray(mount.gravity)
    np.testing.assert_allclose(np.linalg.norm(g), G)
    # Shortest rotation into the horizontal floor frame; yaw fixed by the
    # original root frame. Gravity must point straight down after rotation.
    origin_z = -g / G
    axis = np.cross(origin_z, [0.0, 0.0, 1.0])
    rotation = Rotation.from_rotvec(
        axis * np.arctan2(np.linalg.norm(axis), origin_z[2]) / np.linalg.norm(axis)
    )
    np.testing.assert_allclose(rotation.apply(g), [0.0, 0.0, -G], atol=1e-12)
    feet, maps = floor_maps(HALF)
    root = model.body("joint0").id
    mass = float(model.body_subtreemass[root])
    weight = np.array([0, 0, -G * mass])
    poses = [("home", [0.0, 0.0, 0.0, 0.0])] + [
        (move["phase"], h["last_screened_output_deg"])
        for move, h in zip(live["arm_moves"], mech["reversal"]["history"], strict=True)
        if move["state"] == "completed"
    ]
    force = 10.0
    mu = 0.20
    rows = []
    for phase, q in poses:
        data.qpos[:] = np.radians(q)
        mujoco.mj_forward(model, data)
        cg = ROOT + rotation.apply(data.subtree_com[root])
        wrench = np.r_[weight, np.cross(cg, weight)]
        nominal = maps @ wrench
        np.testing.assert_allclose(nominal.sum(axis=0), -weight, atol=1e-8)
        tcp = data.site("tcp")
        for d in (0.025, 0.05):
            point = ROOT + rotation.apply(tcp.xpos + d * tcp.xmat.reshape(3, 3)[:, 2])
            trans = np.vstack([np.eye(3), np.cross(point, np.eye(3)).T])
            response = maps @ trans
            # Each corner's vertical reaction is affine in the tool force.
            normal = nominal[:, 2] - force * np.linalg.norm(response[:, 2, :], axis=1)
            shear = (
                np.linalg.norm(nominal[:, :2], axis=1)
                + force * np.linalg.svd(response[:, :2, :], compute_uv=False)[:, 0]
            )
            pad = int(np.argmax(shear / mu - normal))
            edges = []
            for dim, other in [(0, 1), (1, 0)]:
                for side in (-1.0, 1.0):
                    mask = feet[:, dim] * side > 0
                    normal_edge = nominal[mask, 2].sum() - force * np.linalg.norm(
                        response[mask, 2, :].sum(axis=0)
                    )
                    edges.append(max(0.0, -2 * normal_edge / G))
            rows.append(
                dict(
                    phase=phase,
                    pose_deg=q,
                    contact_mm=d * 1000,
                    tip_threshold_kg=max(edges),
                    four_pad_threshold_kg=max(0.0, -4 * min(normal) / G),
                    sufficient_no_slip_kg=max(
                        0.0, 4 * (shear[pad] / mu - normal[pad]) / G
                    ),
                    limiting_pad_xy_m=feet[pad].tolist(),
                )
            )
    result = dict(
        committed_endpoints_including_home=len(poses),
        mass_on_arm_kg=mass,
        root_xyz_m=ROOT.tolist(),
        half_span_m=HALF,
        mu=mu,
        external_force_radius_n=force,
        scope="Static endpoints; mass of a centered stationary bench. No credit for the foot and support plate; no acceleration, tolerance or independent guide load.",
        **{
            key: max(rows, key=lambda r: r[key])
            for key in (
                "tip_threshold_kg",
                "four_pad_threshold_kg",
                "sufficient_no_slip_kg",
            )
        },
    )
    acceptance.save(OUT / case / "floor-endpoints.json", result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", choices=["microscope", "paired-light"])
    evaluate(p.parse_args().case)
