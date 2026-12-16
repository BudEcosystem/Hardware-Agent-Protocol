"""Replay the recorded microscope joint poses and bound socket motion from the five machined elbows."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))
from kit import EXITS, Layout, transform
from link_fea import geometry_id


def at_pose(layout, angles, tool_offset, compliance):
    frames, tip = layout.frames(angles)
    tip_rotation = tip[:3, :3]
    axis = tip_rotation[:, 2]
    tcp = tip[:3, 3] + tip_rotation @ tool_offset
    matrix = np.zeros((6, 6))
    for (kind, _), frame in zip(layout.modules, frames, strict=True):
        if kind == "joint":
            continue
        rotation = frame[:3, :3]
        arm = tcp - (frame @ EXITS[kind])[:3, 3]
        # Map local output translation and rotation into global tool motion.
        shift = np.zeros((6, 6))
        shift[:3, :3] = shift[3:, 3:] = rotation
        shift[:3, 3:] = np.cross(rotation.T, arm).T
        matrix += shift @ compliance @ shift.T
    force_map = matrix[:3, :3]
    spindle = 1000 * matrix[:3, 3:] @ axis
    # The 10 N force lies in a ball. Either sign of the independent 1 N·m couple is allowed.
    projection = force_map.T @ axis
    magnitude = np.linalg.norm(projection)
    witness = 10 * projection / magnitude
    sign = 1 if axis @ spindle >= 0 else -1
    axial = 10 * magnitude + abs(axis @ spindle)
    check = (force_map @ witness + sign * spindle) @ axis
    np.testing.assert_allclose(check, axial, rtol=1e-10)
    return dict(
        max_axial_um=float(1000 * axial),
        maximizing_force_base_n=witness.tolist(),
        maximizing_couple_flange_nm=[0, 0, sign],
        worst_3d_force_only_um=float(10000 * np.linalg.eigvalsh(force_map)[-1]),
        pure_spindle_couple_displacement_um=float(1000 * np.linalg.norm(spindle)),
        combined_3d_upper_bound_um=float(
            1000 * (10 * np.linalg.eigvalsh(force_map)[-1] + np.linalg.norm(spindle))
        ),
    )


def replay(captures, installed, manifest):
    spec = json.loads(installed.read_bytes())
    layout = Layout(spec["modules"], 0, 0)
    if layout.axes != 6 or [kind for kind, _ in layout.modules] != [
        "joint",
        "elbow",
    ] * 5 + ["joint"]:
        raise ValueError(
            "Expected the six-axis microscope arm with five structural elbows"
        )
    tool = spec["rigid_tool"]
    clock = transform(roll_z=90 * tool["clock_quarters"])
    tool_offset = clock[:3, :3] @ tool["work_point_mm"]
    library = json.loads((HERE / "compliance-library.json").read_bytes())
    record = library[geometry_id(HERE / "stock/elbow.step")]
    compliance = np.asarray(record["meshes"][-1]["compliance"])
    qualification = json.loads((captures / "qualification.json").read_bytes())
    manifest_digest = sha256(manifest.read_bytes()).hexdigest()
    if manifest_digest != qualification["runtime_sha256_manifest"]:
        raise ValueError("Runtime manifest and mission qualification differ")
    hashes = {
        name: digest
        for digest, name in (
            line.split("  ", 1) for line in manifest.read_text().splitlines()
        )
    }
    assembly_key = (
        "hardware/actuator/modular/generated/post-mount/chd-25/pickup/assembly.json"
    )
    if hashes[assembly_key] != sha256(installed.read_bytes()).hexdigest():
        raise ValueError("Pickup assembly differs from the captured runtime")
    cache = {}
    summaries = []
    for case in qualification["cases"]:
        name = case["case"]
        path = captures / name / "mission.json"
        if sha256(path.read_bytes()).hexdigest() != case["mission_sha256"]:
            raise ValueError(f"Mission capture digest mismatch in {name}")
        mission = json.loads(path.read_bytes())
        best = {}
        counts = Counter()

        def observe(angles, label, station, move_no, sample, bucket):
            key = tuple(angles)
            if key not in cache:
                cache[key] = at_pose(layout, key, tool_offset, compliance)
            result = cache[key]
            counts[bucket] += 1
            metrics = best.setdefault(bucket, {})
            for field in (
                "max_axial_um",
                "worst_3d_force_only_um",
                "pure_spindle_couple_displacement_um",
                "combined_3d_upper_bound_um",
            ):
                if field not in metrics or result[field] > metrics[field]["value_um"]:
                    metrics[field] = dict(
                        value_um=result[field],
                        pose_deg=key,
                        operation=label,
                        station=station,
                        move_index=move_no,
                        sample=sample,
                    )
                    if field == "max_axial_um":
                        metrics[field].update(
                            force_base_n=result["maximizing_force_base_n"],
                            couple_flange_nm=result["maximizing_couple_flange_nm"],
                        )

        for move_no, (move, motion) in enumerate(
            zip(mission["moves"], mission["rounded_harness"]["motions"], strict=True)
        ):
            label, station = move["label"], move["station"]
            for j, sample in enumerate(motion["geometry_samples"]):
                observe(sample["pose_deg"], label, station, move_no, j, "geometry")
                if label == "turn":
                    observe(sample["pose_deg"], label, station, move_no, j, "turn")
            observe(move["settled_deg"], label, station, move_no, "settled", "settled")
        summaries.append(
            dict(
                case=name,
                mission_sha256=case["mission_sha256"],
                disposition=case["system"],
                sample_counts=dict(counts),
                maximum_by_scope=best,
            )
        )
    return dict(
        tool_work_point_flange_mm=tool_offset.tolist(),
        assembly_sha256=sha256(installed.read_bytes()).hexdigest(),
        runtime_manifest_sha256=manifest_digest,
        elbow_geometry_id=record["geometry_id"],
        force_bound_n=10,
        spindle_couple_bound_nm=1,
        unique_poses=len(cache),
        cases=summaries,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path)
    parser.add_argument("assembly", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    args.output.write_text(
        json.dumps(
            replay(
                args.captures,
                args.assembly,
                args.manifest
                or args.captures.parent / "six-axis-runtime/SHA256SUMS.txt",
            ),
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )
