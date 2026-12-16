"""Quasi-static six-axis insertion and extraction on the proposed overhead knob rack."""

import json
from itertools import product
import numpy as np
import mujoco

from workcell.microscope_acceptance.acceptance import sources

sources()
from joint_mount_chd25_pickup_rack import (
    DEST,
    Fitted25,
    PickupRack,
    STATIONS,
    STATION_HEIGHT,
    STATION_RADIUS,
    solve_pose,
    target,
)
from joint_mount_chd25_pickup_precision import Compliance, BEARING_Z
from joint_mount_chd_trial import candidate_chain
from joint_mount_socket_limits import skew
from joint_mount_guide_contact import Guide, solve, inlet_samples
from pickup_rack import radial


def build_path(plant, model, station, angle, seed):
    withdrawal = np.linspace(25, 0, 51)
    poses, qs, gravity, encoder, clear = [], [], [], [], []
    ids = plant.model.geom
    keep = np.array(
        [
            (i, j) != (ids("rigid-tool-2").id, ids(station + "-arbor").id)
            for i, j in plant.clearance_pairs
        ]
    )
    assert sum(~keep) == 1
    for distance in withdrawal:
        frame = target(angle, distance)
        seed = solve_pose(plant, frame, seed)
        d = plant.state(seed)
        delta = (
            d.geom_xpos[plant.clearance_pairs[:, 0]]
            - d.geom_xpos[plant.clearance_pairs[:, 1]]
        )
        near = np.sum(delta**2, axis=1) <= plant.clearance_radius_sq

        clear.append(
            min(
                mujoco.mj_geomDistance(plant.model, d, int(i), int(j), 0.1, None) * 1000
                for i, j in plant.clearance_pairs[keep & near]
            )
        )
        poses.append(frame)
        qs.append(seed)
        gravity.append(d.qfrc_bias.copy())
    poses = np.array(poses)
    flange, C, J = candidate_chain(
        plant.layout,
        np.radians(qs),
        {"elbow": model.elbow, **model.adapters},
        foundation=model.foundation,
        mechanical=dict(
            bearing_nm_rad=125000, gear_nm_rad=13000, bearing_z_mm=BEARING_Z
        ),
    )
    np.testing.assert_allclose(poses, flange, atol=1e-5)
    rot = poses[:, :3, :3]
    lever = 50 * rot[:, :, 2]
    X = np.zeros_like(C)
    X[:, :3, :3] = X[:, 3:, 3:] = rot
    X[:, :3, 3:] = skew(lever) @ rot
    C += X @ model.socket @ X.transpose(0, 2, 1)
    # Independent mouth-only model checks the transported wrench reference and units.
    force_map = np.concatenate(
        (np.tile(np.eye(3), (len(C), 1, 1)), skew(lever)), axis=1
    )
    mouth = force_map.transpose(0, 2, 1) @ C @ force_map
    for q, A, R, twist_jac, flange_pose in zip(qs, mouth, rot, J, poses, strict=True):
        verification = model.sample(q)
        lateral = np.linalg.norm(R[:, :2].T @ A, ord=2)
        np.testing.assert_allclose(lateral, verification["lateral_mm_per_n"], rtol=1e-8)
        origin = STATION_RADIUS * radial(angle) + [0, 0, STATION_HEIGHT]
        # Project half of one encoder count per axis at both ends of the arbor.
        endpoints = [origin, origin - 18 * radial(angle)]
        projected = []
        for point in endpoints:
            jac = twist_jac[:3] - skew(point - flange_pose[:3, 3]) @ twist_jac[3:]
            projected.append(
                np.linalg.norm(model.signs @ jac.T @ R[:, :2], axis=1).max()
            )
        encoder.append(np.pi / 65536 * max(projected))
    return (poses, C, J, np.array(gravity)), np.array(encoder), clear, qs[-1]


def evaluate():
    plant = PickupRack(Fitted25.read(DEST / "assembly.json"), overhead=True)
    compliance = Compliance(plant)
    seeds = json.loads((DEST / "station-screen.json").read_bytes())["stations"]
    directions = np.array(
        [v for v in product((-1, 0, 1), repeat=3) if any(v)], dtype=float
    )
    directions *= 10 / np.linalg.norm(directions, axis=1)[:, None]
    records = []
    witnesses = {}
    station_frames = {}
    seats = {}
    for name, angle in STATIONS.items():
        frame, counts, gaps, seated = build_path(
            plant, compliance, name, angle, seeds[name]["pose_deg"]
        )
        seats[name] = seated.tolist()
        axis = radial(angle)
        origin = STATION_RADIUS * axis + [0, 0, STATION_HEIGHT]
        world_from_cad = np.eye(4)
        world_from_cad[:3, :3] = np.column_stack(
            (axis, -np.cross([0, 0, 1], axis), [0, 0, -1])
        )
        world_from_cad[:3, 3] = origin - world_from_cad[:3, :3] @ [0, 0, 236]
        station_frames[name] = world_from_cad.tolist()
        cases = [
            (
                "nominal",
                Guide(compliance_yz_mm_n=(1 / 150, 0, 1 / 150)),
                directions,
                (-1, 1),
            ),
            (
                "soft_support",
                Guide(compliance_yz_mm_n=(1 / 25, 0, 1 / 25)),
                [[0, 10, 0]],
                (1,),
            ),
            (
                "offset_inlet",
                Guide(compliance_yz_mm_n=(1 / 150, 0, 1 / 150), center_yz_mm=(2.4, 0)),
                [[0, -10, 0]],
                (1,),
            ),
        ]
        for label, guide, loads, slides in cases:
            for force, slide in product(loads, slides):
                kw = dict(
                    nonlinear_reference_gear=False,
                    station_origin_mm=origin,
                    slide=slide,
                )
                args = (*frame, axis, force, 0.004, guide)
                free = solve(*args, **kw, free_only=True)
                entering = inlet_samples(free["free_nose_mm"])
                capture = min(free["free_capture_margin_mm"][entering])
                row = dict(
                    station=name,
                    case=label,
                    force_station_n=list(force),
                    slide=slide,
                    capture_margin_mm=float(capture),
                    minimum_other_pair_gap_mm=min(gaps),
                )
                if capture > 0:
                    result = solve(*args, **kw)
                    coupled = result["nose"] >= -18
                    assert coupled.any() and not coupled[0] and coupled[-1]
                    error = result["lateral_mm"] + counts
                    peak = int(np.argmax(np.where(coupled, error, -np.inf)))
                    row.update(
                        peak_registration_plus_encoder_mm=float(error[peak]),
                        peak_incremental_registration_mm=float(
                            max(result["lateral_mm"][coupled])
                        ),
                        withdrawal_at_peak_mm=25 - 0.5 * peak,
                        peak_joint_demand_nm=float(
                            abs(frame[3] - result["external_joint_nm"]).max()
                        ),
                        peak_guide_force_n=float(
                            np.linalg.norm(result["radial_n"], axis=1).max()
                        ),
                        peak_equilibrium_residual_n=float(result["residual_n"].max()),
                    )
                    witness = witnesses.get((name, label))
                    if witness is None or error[peak] > witness["error_mm"]:
                        # Transform into the flipped overhead guide CAD frame. Stock post front is at (0,0,236).
                        world_to_local = world_from_cad[:3, :3].T
                        poses = []
                        for k in sorted(set([peak, len(error) - 1])):
                            T = np.eye(4)
                            T[:3, :3] = world_to_local @ result["R"][k]
                            T[:3, 3] = world_to_local @ (result["x"][k] - origin) + [
                                0,
                                0,
                                236,
                            ]
                            support = np.r_[0, -result["support_displacement_mm"][k]]
                            poses.append(
                                dict(
                                    withdrawal_mm=25 - k * 0.5,
                                    tool_to_station=T.tolist(),
                                    support_offset_mm=support.tolist(),
                                )
                            )
                        witnesses[name, label] = dict(
                            station=name,
                            case=label,
                            error_mm=float(error[peak]),
                            force_station_n=list(force),
                            slide=slide,
                            poses=poses,
                        )
                records.append(row)
        print(name, flush=True)
    return dict(
        layout=plant.layout.identity,
        withdrawal_step_mm=0.5,
        world_from_station_cad_mm=station_frames,
        seated_joint_deg=seats,
        rows=records,
        witnesses=list(witnesses.values()),
    )


if __name__ == "__main__":
    (DEST / "guided-approach.json").write_text(json.dumps(evaluate(), indent=2) + "\n")
