"""Intersect the actual gripped glass and J12 follower at five unpowered clip positions."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import manifold3d as m
import numpy as np
import trimesh

HERE = Path(__file__).resolve().parent
DONOR = HERE.parents[1] / "first-pickup/review/First-pickup.blend"
OUT = HERE.parent / "review/stage-clip-cut.json"


def solid(vertices, faces):
    # Blender bevels split normals. Merge exactly coincident mesh vertices
    # before asking the solid kernel to compute a volume.
    a = trimesh.Trimesh(vertices=vertices, faces=faces, process=True)
    if a.volume < 0:
        a.invert()
    assert a.is_watertight and a.volume > 0
    item = m.Manifold(
        m.Mesh(
            np.asarray(a.vertices, dtype=np.float32),
            np.asarray(a.faces, dtype=np.uint32),
        )
    )
    assert item.status() == m.Error.NoError and item.volume() > 0
    return item


def check(meshes):
    with np.load(meshes, allow_pickle=False) as archive:
        names = archive["names"].tolist()
        poses = archive["poses"]
        parts = [
            solid(archive[f"vertices{i}"], archive[f"triangles{i}"])
            for i in range(len(names))
        ]
    # The sprung clip translates in world Y; open = smallest Y.
    idx_open = int(poses[:, 1, 1, 3].argmin())
    idx_closed = int(poses[:, 1, 1, 3].argmax())
    assert np.allclose(poses[:, 1:, :3, :3], poses[0, 1:, :3, :3])
    lift = poses[idx_closed, 1:, 1, 3] - poses[idx_open, 1:, 1, 3]
    assert np.allclose(lift, 1.40, atol=1e-5), lift
    rows = []
    for i, pose in enumerate(poses):
        sheet = parts[0].transform(pose[0, :3])
        bounds = np.array(sheet.bounding_box()).reshape(2, 3)
        center = bounds.mean(axis=0)
        # Select the stage approach recorded in the donor, including several
        # completely clear frames at each end as an independent negative control.
        if abs(center[1] + 32) > 1 or center[0] < -85:
            continue

        def volumes(transforms):
            return [
                max(0.0, (sheet ^ part.transform(transform[:3])).volume())
                for part, transform in zip(parts[1:], transforms)
            ]

        row = {
            "frame": i + 1,
            "glass_center_mm": center.round(5).tolist(),
            "commanded_intersections_mm3": volumes(pose[1:]),
        }
        row["cut_intersections_mm3"] = [
            volumes((1 - f) * poses[idx_open, 1:] + f * poses[idx_closed, 1:])
            for f in (0, 0.25, 0.5, 0.75, 1)
        ]
        rows.append(row)
    assert len(rows) > 20
    worst = max(rows, key=lambda r: r["cut_intersections_mm3"][-1][0])
    near = min(rows, key=lambda r: abs(r["glass_center_mm"][0] + 30))
    closed = near["cut_intersections_mm3"][-1][0]
    assert closed > 0.01 and near["cut_intersections_mm3"][0][0] < 1e-7
    assert any(
        r["glass_center_mm"][0] < -60 and max(r["cut_intersections_mm3"][-1]) < 1e-7
        for r in rows
    )
    return dict(
        source=DONOR.name,
        source_sha256=sha256(DONOR.read_bytes()).hexdigest(),
        solids=names,
        loaded_stage_travel_frames=len(rows),
        modeled_clip_stroke_mm=round(float(lift[0]), 3),
        clip_closure_fractions=[0, 0.25, 0.5, 0.75, 1],
        at_near_30mm=near,
        maximum_nominal_rubber_overlap_mm3=worst["cut_intersections_mm3"][-1][0],
        max_metal_overlap_mm3=max(
            max(v[1:]) for r in rows for v in r["cut_intersections_mm3"]
        ),
        limits="Rigid stationary sheet at each native frame. Partial or complete passive spring return is a counterfactual; real servo backdrive, rubber forces, coast and glass strength are unmeasured.",
        rows=rows,
    )


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--blender", default="blender")
    p.add_argument("--record", action="store_true")
    args = p.parse_args()
    with TemporaryDirectory() as tmp:
        data = Path(tmp) / "clip.npz"
        subprocess.run(
            [
                args.blender,
                "-b",
                str(DONOR),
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
        result = check(data)
    if args.record:
        OUT.write_text(json.dumps(result, indent=2) + "\n")
    else:
        assert json.loads(OUT.read_text()) == result
    print(
        {
            k: result[k]
            for k in (
                "loaded_stage_travel_frames",
                "maximum_nominal_rubber_overlap_mm3",
                "max_metal_overlap_mm3",
            )
        }
    )
