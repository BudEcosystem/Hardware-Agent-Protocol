"""Estimate structural holding torque and passive-body elastic motion at one assembled pose."""

import argparse
import csv
from hashlib import sha256
from pathlib import Path

import numpy as np

from build import HERE, Chain, link_family, moving_joint_part, read, save, transform
from compare import leaves
from link_fea import geometry_id

DRIVE_KG = {"CHD-25-100": 1.7, "CHD-20-100": 1.1}
ALUMINUM = {"rear-plate", "rotor-adapter", "stator-carrier", "elbow", "link"}
STEEL = {"joint-key", "key", "screw", "washer"}
STEEL_PREFIX = ("post-", "rear-screw-", "rear-washer-", "stator-screw-", "rotor-screw-")


def mass_kg(part, model, volume):
    if part.startswith("CHD-"):
        fraction = {"CHD-housing-envelope": 10 / 11, "CHD-rotor-envelope": 1 / 11}[part]
        return fraction * DRIVE_KG[model]
    if part in ALUMINUM:
        return volume * 2.7e-6
    if part in STEEL or part.startswith(STEEL_PREFIX):
        return volume * 7.85e-6
    raise ValueError(f"Unknown material for {part}")


def load_case(path):
    data = read(path)
    vectors = (
        "gravity_base_m_s2",
        "point_flange_mm",
        "process_force_base_n",
        "process_couple_flange_nm",
    )
    if set(data) != {*vectors, "payload_kg"}:
        raise ValueError("Expected the five fields in bench-load.json")
    result = []
    for k in vectors:
        v = np.asarray(data[k], dtype=float)
        if v.shape != (3,) or not np.isfinite(v).all():
            raise ValueError(f"{k} must be a finite 3-vector")
        result.append(v)
    kg = float(data["payload_kg"])
    if not np.isfinite(kg) or kg < 0:
        raise ValueError("payload_kg must be finite and nonnegative")
    return (*result, kg)


def body_groups(build, frames, pose):
    shapes = leaves(build / "structure.step")
    with (build / "solid-to-piece.csv").open() as f:
        rows = list(csv.DictReader(f))
    if len(rows) != len(shapes) or {r["STEP name"] for r in rows} != shapes.keys():
        raise ValueError("STEP and BOM leaf sets differ")
    groups = {}
    for row in rows:
        name = row["STEP name"]
        index = int(row["station"]) - 1
        seam = name.startswith("seam-")
        part = name.rsplit("-", 1)[-1] if seam else name.split("-", 2)[2]
        shape = shapes[name]
        mass = mass_kg(part, row["group"], shape.Volume())
        moving = not seam and moving_joint_part(part)
        weight, first = groups.get((index, moving), (0.0, np.zeros(3)))
        groups[index, moving] = (
            weight + mass,
            first + mass * np.array(shape.Center().toTuple()),
        )
    bodies = []
    for (index, moving), (kg, first) in sorted(groups.items()):
        frame = frames[index]
        if moving:
            frame = frame @ transform(roll_z=pose[index])
        center = first / kg
        local = frame[:3, :3].T @ (center - frame[:3, 3])
        bodies.append((index, moving, kg, center, local))
    return bodies


def point(frame, local):
    return frame[:3, 3] + frame[:3, :3] @ local


def analyze(build, load, extra):
    recipe = read(build / "recipe.json")
    chain = Chain(recipe["modules"], recipe.get("link_lengths_mm", Ellipsis))
    q = np.asarray(recipe["pose_deg"], dtype=float)
    frames, flange = chain.frames(q)
    digest = sha256((build / "structure.step").read_bytes()).hexdigest()
    if digest != read(build / "build.json")["structure_sha256"]:
        raise ValueError("Structure STEP differs from the build record")
    recorded = read(build / "frames.json")
    np.testing.assert_allclose(flange, recorded["flange_mm"], atol=1e-9, rtol=0)
    for f, station in zip(frames, recorded["stations"], strict=True):
        np.testing.assert_allclose(f, station["input_mm"], atol=1e-9, rtol=0)
    joints = [i for i, (kind, _) in enumerate(chain.modules) if kind == "joint"]
    angle = dict(zip(joints, q, strict=True))
    bodies = body_groups(build, frames, angle)
    gravity, offset, force, local_couple, payload = load_case(load)
    tcp = point(flange, offset)
    couple = flange[:3, :3] @ local_couple
    tip_force = force + payload * gravity
    rows = []
    for i in joints:
        origin, axis = frames[i][:3, 3], frames[i][:3, 2]
        body_torque = sum(
            np.cross(c - origin, kg * gravity) @ axis / 1000
            for k, moving, kg, c, _ in bodies
            if k > i or (i == k and moving)
        )
        payload_torque = np.cross(tcp - origin, payload * gravity) @ axis / 1000
        process_torque = np.cross(tcp - origin, force) @ axis / 1000 + couple @ axis
        rows.append(
            dict(
                station=i + 1,
                body_gravity_nm=-body_torque,
                payload_gravity_nm=-payload_torque,
                process_nm=-process_torque,
                total_holding_nm=-(body_torque + payload_torque + process_torque),
            )
        )

    # Independently differentiate total gravitational and tool work via forward kinematics.
    def work(angles):
        placed, tip = chain.frames(angles)
        a = dict(zip(joints, angles, strict=True))
        result = tip_force @ point(tip, offset) / 1000
        for i, moving, kg, _, local in bodies:
            frame = placed[i] @ transform(roll_z=a[i]) if moving else placed[i]
            result += kg * gravity @ point(frame, local) / 1000
        rot = tip[:3, :3] @ flange[:3, :3].T
        skew = (rot - rot.T) / 2
        return result + couple @ np.array([skew[2, 1], skew[0, 2], skew[1, 0]])

    from kit import LIMIT_DEG

    for j, row in enumerate(rows):
        a, b = q.copy(), q.copy()
        a[j] = max(-LIMIT_DEG, a[j] - 1e-5)
        b[j] = min(LIMIT_DEG, b[j] + 1e-5)
        check = -(work(b) - work(a)) / np.deg2rad(b[j] - a[j])
        row["virtual_work_error_nm"] = abs(check - row["total_holding_nm"])
        np.testing.assert_allclose(check, row["total_holding_nm"], atol=1e-5, rtol=1e-6)

    library = read(HERE / "compliance-library.json")
    for path in extra:
        entry = read(path)
        library[entry["geometry_id"]] = entry
    passive = []
    tool_matrix = np.zeros((6, 6))
    delta = np.zeros(6)
    missing = []
    for i, (kind, _) in enumerate(chain.modules):
        if kind == "joint":
            continue
        family = kind if kind == "elbow" else link_family(chain.lengths[i])
        step = (
            HERE / "stock" if family in ("elbow", "link") else build / "custom-parts"
        ) / (family + ".step")
        ref = library.get(geometry_id(step))
        if ref is None:
            missing.append(dict(station=i + 1, family=family))
            continue
        if ref["part"] != kind or (
            kind == "link" and ref["face_spacing_mm"] != chain.lengths[i]
        ):
            raise ValueError(f"Mesh record does not match {family}")
        rotation = frames[i][:3, :3]
        lever = tcp - (frames[i] @ chain.exit(i))[:3, 3]
        # Columns are local output wrenches from unit base-frame forces/moments at TCP.
        mapping = np.zeros((6, 6))
        mapping[:3, :3] = mapping[3:, 3:] = rotation.T
        mapping[3:, :3] = rotation.T @ np.cross(lever, np.eye(3)).T
        c = mapping.T @ np.asarray(ref["meshes"][-1]["compliance"]) @ mapping
        contribution = c @ np.r_[force, 1000 * couple]
        passive.append(
            dict(
                station=i + 1,
                family=family,
                translation_mm=contribution[:3].tolist(),
                rotation_rad=contribution[3:].tolist(),
            )
        )
        tool_matrix += c
        delta += contribution
    total_mass = sum(b[2] for b in bodies)
    base_moment = (
        np.cross(tcp, tip_force) / 1000
        + couple
        + sum(np.cross(c, kg * gravity) / 1000 for _, _, kg, c, _ in bodies)
    )
    reaction = -(total_mass * gravity + tip_force)
    support_moment = -base_moment
    pressure_point = None
    if reaction[2] > 0:
        pressure_point = (
            1000 * np.array([-support_moment[1], support_moment[0]]) / reaction[2]
        ).tolist()
    return dict(
        structure_sha256=digest,
        load=read(load),
        pose_deg=q.tolist(),
        flange_tool_point_base_mm=tcp.tolist(),
        structure_mass_kg=total_mass,
        total_gravity_and_process_support_force_n=reaction.tolist(),
        support_moment_at_base_origin_nm=support_moment.tolist(),
        equivalent_normal_reaction_point_base_xy_mm=pressure_point,
        joints=rows,
        passive_stations=passive,
        missing_compliance=missing,
        process_only_passive_translation_mm=None if missing else delta[:3].tolist(),
        process_only_passive_rotation_rad=None if missing else delta[3:].tolist(),
        worst_passive_translation_mm_under_10n_zero_couple=None
        if missing
        else float(10 * np.linalg.eigvalsh(tool_matrix[:3, :3])[-1]),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("build", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--load", type=Path, default=HERE / "bench-load.json")
    p.add_argument("--mesh-record", type=Path, action="append", default=[])
    args = p.parse_args()
    save(args.output, analyze(args.build, args.load, args.mesh_record))
