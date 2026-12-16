"""Check the native driven stage pad and steelwork at the modeled glass crossings."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

from cam_profile import CLOSED_HEIGHT, OPEN, OPEN_HEIGHT, normal, support
from clip_sweep import HERE, solid

FOLDER = HERE / "review"
MODEL = FOLDER / "Stage-cam.blend"


def verify(data):
    with np.load(data, allow_pickle=False) as archive:
        poses = archive["poses"]
        names = archive["names"].tolist()
        solids = [
            solid(archive[f"vertices{i}"], archive[f"triangles{i}"])
            for i in range(len(names))
        ]
    with np.load(FOLDER / "cam-mesh.npz", allow_pickle=False) as archive:
        vertices = archive["vertices"]
        face = vertices[vertices[:, 2] < -1.699, :2]
    error = max(
        abs(max(face @ normal(a)) - support(a)) for a in np.linspace(-20, 116, 401)
    )
    assert error < 0.002, error
    # Rigid displacement comes from the independently evaluated follower and its four children.
    closed_y = poses[:, 1, 1, 3].max()
    travel = closed_y - poses[:, 1, 1, 3]
    assert abs(travel[12] - (OPEN_HEIGHT - CLOSED_HEIGHT)) < 1e-4
    assert names[-2:] == [
        "SC1 | one-piece cam and spindle",
        "Stage holder • cam contact shoe",
    ]
    gaps = []
    contact_volumes = []
    # The mechanical stage can translate between frames. Use the saved world
    # matrices of both bodies and test every distinct relative orientation.
    poses_seen = set()
    for pose in poses:
        cam_pose, shoe_pose = pose[-2:]
        relative = np.linalg.inv(shoe_pose) @ cam_pose
        key = tuple(relative.round(6).flat)
        if key not in poses_seen:
            poses_seen.add(key)
            cam_shape = solids[-2].transform(relative[:3])
            gaps.append(cam_shape.min_gap(solids[-1], 0.2))
            contact_volumes.append(max(0.0, (cam_shape ^ solids[-1]).volume()))
    assert max(gaps) < 0.002 and max(contact_volumes) < 0.0002
    poses, solids, names = poses[:, :-2], solids[:-2], names[:-2]
    rows = []
    for frame, (transforms, stroke) in enumerate(zip(poses, travel), 1):
        sheet = solids[0].transform(transforms[0, :3])
        low, high = np.array(sheet.bounding_box()).reshape(2, 3)
        center = (low + high) / 2
        if (
            abs(center[1] + 32) > 1
            or center[0] < -85
            or abs(stroke - (support(OPEN) - support(0))) > 1e-4
        ):
            continue
        volumes = []
        for shifts in (-0.04, 0, 0.04):
            row = []
            for part, pose in zip(solids[1:], transforms[1:]):
                p = pose.copy()
                p[1, 3] += shifts
                row.append(max(0, (sheet ^ part.transform(p[:3])).volume()))
            volumes.append(row)
        rows.append(
            dict(
                frame=frame,
                center_mm=center.round(4).tolist(),
                intersections_mm3=volumes,
            )
        )
    assert len(rows) >= 10 and any(abs(r["center_mm"][0] + 30) < 1 for r in rows)
    worst = max(max(v) for row in rows for v in row["intersections_mm3"])
    assert worst < 1e-6, worst
    return dict(
        native_model=MODEL.name,
        native_sha256=sha256(MODEL.read_bytes()).hexdigest(),
        installed_frame_count=len(poses),
        held_open_stage_frames=len(rows),
        cam_to_shoe_relative_poses=len(poses_seen),
        largest_cam_to_shoe_gap_mm=max(gaps),
        largest_cam_to_shoe_intersection_mm3=max(contact_volumes),
        max_profile_tessellation_residual_mm=error,
        follower_offsets_mm=[-0.04, 0, 0.04],
        solids=names,
        maximum_open_intersection_mm3=worst,
        rows=rows,
        limits="Cut starts seated on the open flat. Drift, spring failure, impact, glass mobility, actual gearbox fit and sensor thresholds are unmeasured.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--blender", default="blender")
    p.add_argument("--record", action="store_true")
    args = p.parse_args()
    with TemporaryDirectory() as temp:
        data = Path(temp) / "clip.npz"
        subprocess.run(
            [
                args.blender,
                "-b",
                str(MODEL),
                "--python-exit-code",
                "1",
                "-P",
                str(HERE / "clip_meshes.py"),
                "--",
                str(data),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        result = verify(data)
    destination = FOLDER / "stage-cam-check.json"
    if args.record:
        destination.write_text(json.dumps(result, indent=2) + "\n")
    else:
        assert json.loads(destination.read_text()) == result
    print({k: v for k, v in result.items() if k not in ("rows", "solids")})
