"""Replay the native wire-level cut positions against the Blender slide, pad and steelwork."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

from cam_profile import CLOSED_HEIGHT, support
from clip_sweep import HERE, solid

MODEL = HERE / "review/Stage-cam.blend"
PLANT = HERE.parents[3] / "loader/review/retained/plant.json"
PROOF = HERE / "review/stage-transfer-cuts.json"


def replay(blender, plant):
    cases = [
        r
        for r in json.loads(plant.read_text())["runs"]
        if r.get("trigger") == "stage-crossing"
    ]
    assert len(cases) == 6
    requests = []
    for r in cases:
        before, after = r["before"], r["after"]
        assert before["stock_mm"] == after["stock_mm"]
        assert before["holders"] == after["holders"] == ["jaw-travel-bolt"]
        assert r["TL_fault"] == 2 and not r["owner"] and not r["landed"]
        requests.append(dict(direction=r["direction"], plant_x_mm=after["stock_mm"][0]))
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "cuts.json").write_text(json.dumps(requests))
        subprocess.run(
            [
                blender,
                "-b",
                str(MODEL),
                "--python-exit-code",
                "1",
                "-P",
                str(HERE / "cut_poses.py"),
                "--",
                str(folder),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        with np.load(folder / "cut-poses.npz", allow_pickle=False) as mesh:
            names = mesh["names"].tolist()
            solids = [
                solid(mesh[f"vertices{i}"], mesh[f"triangles{i}"])
                for i in range(len(names))
            ]
            rows = []
            for i, run in enumerate(cases):
                frame, x, y, z, stroke = mesh[f"state{i}"]
                transforms = mesh[f"poses{i}"]
                sheet = solids[0].transform(transforms[0, :3])

                def intersects(opening):
                    volumes = []
                    for shape, pose in zip(solids[1:], transforms[1:]):
                        adjusted = pose.copy()
                        adjusted[1, 3] += stroke - opening
                        volumes.append(
                            max(0.0, (sheet ^ shape.transform(adjusted[:3])).volume())
                        )
                    return volumes

                before, after = run["before"], run["after"]
                # Sample the whole passive return on this fixed sheet, including the intervening
                # peak. The actual wire case reached the terminal in the recorded 'after' state.
                end, start = after["cam_deg"], before["cam_deg"]
                samples = [
                    intersects(support(a) - CLOSED_HEIGHT)
                    for a in np.linspace(start, end, max(2, int(abs(end - start)) + 1))
                ]
                endpoints = [intersects(s["clip_mm"]) for s in (before, after)]
                assert max(endpoints[0]) < 1e-6
                assert max(max(v[1:]) for v in samples) < 1e-6
                if run["applied_cam_work_to_close_mJ"] > 0.1:
                    assert end == 0 and endpoints[1][0] > 0.01
                else:
                    assert end == start and max(endpoints[1]) < 1e-6
                rows.append(
                    dict(
                        direction=run["direction"],
                        shelf=run["shelf"],
                        body=after["stock_uid"],
                        x_in_plant_mm=after["stock_mm"][0],
                        native_frame=frame,
                        native_glass_center_mm=[x, y, z],
                        work_to_close_mJ=run["applied_cam_work_to_close_mJ"],
                        assumed_preload_N=run["cam_preload_N"],
                        angles_deg=[start, end],
                        measured_shoe_displacements_mm=[
                            before["clip_mm"],
                            after["clip_mm"],
                        ],
                        initial_intersections_mm3=endpoints[0],
                        settled_intersections_mm3=endpoints[1],
                        maximum_intersections_mm3=np.max(samples, axis=0).tolist(),
                    )
                )
    return dict(
        source="Raw TL/TS interrupted by the simulated motor-rail cut and transplanted into the corresponding saved Blender approach.",
        plant_sha256=sha256(plant.read_bytes()).hexdigest(),
        blender_sha256=sha256(MODEL.read_bytes()).hexdigest(),
        solids=names[1:],
        rows=rows,
        limits="Zero coast for X, fixture preload 1 N, directed work toward closure, ideal overdamped response and rigid glass. Rubber overlap measures interference only. Bench loads, actual disturbance and acceleration remain unmeasured.",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--blender", default="blender")
    p.add_argument("--plant", type=Path, default=PLANT)
    p.add_argument("--record", action="store_true")
    args = p.parse_args()
    result = replay(args.blender, args.plant)
    if args.record:
        PROOF.write_text(json.dumps(result, indent=2) + "\n")
    else:
        assert json.loads(PROOF.read_text()) == result
    for row in result["rows"]:
        print(
            row["direction"], row["work_to_close_mJ"], row["settled_intersections_mm3"]
        )
