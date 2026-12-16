"""Replay the installed scanner route with all CHD assembly solids and the terminal tool."""

import asyncio
import json
from types import SimpleNamespace
import numpy as np
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from joint_mount_retention_hms import cli_choice
from joint_mount_commission import mounted
from joint_mount_guide_enrollment import DEST, BASE, MESH, check_installed
from joint_mount_scanner import screen_scene, verify_scene
from assembly_scan.range_microscope import held
from assembly_scan.scan_motion.carriage_camera_release import ScannerCommissioning
from kit import transform


def prepare(layout, target):
    with np.load(MESH) as baseline:
        scene = {k: baseline[k] for k in baseline if not k.startswith("Rack ")}
        expected = {k for k in baseline if k.startswith("Rack ")}
    parts = json.loads((OUT / "arm-placement.json").read_bytes())["chd-arm"]
    pose = json.loads((OUT / "arm-readback.json").read_bytes())["pose_deg"]
    actual, flange = layout.frames(pose)
    home, tip = layout.frames([0] * layout.axes)
    buckets = [[] for _ in home]
    j = iter(pose)
    with np.load(OUT / "arm-mesh.npz") as data:
        for i, ((kind, _), f, neutral) in enumerate(
            zip(layout.modules, actual, home), 1
        ):
            spin = f @ transform(roll_z=next(j)) if kind == "joint" else f
            for label, key, recorded in parts:
                if label.startswith(f"{i:02d}-{kind}-"):
                    moving = kind == "joint" and (
                        key.startswith(("joint/CHD-rotor", "joint/rotor-"))
                        or key == "joint/joint-key"
                    )
                    np.testing.assert_allclose(
                        recorded, spin if moving else f, atol=1e-10
                    )
                    T = neutral
                elif label.startswith(f"seam-{i - 1}-"):
                    T = neutral @ np.linalg.solve(f, recorded)
                elif label == "Terminal socket" and i == len(home):
                    np.testing.assert_allclose(recorded, flange, atol=1e-10)
                    T = tip
                else:
                    continue
                vertices = data[key + " vertices"] @ T[:3, :3].T + T[:3, 3]
                buckets[i - 1].append((label, vertices, data[key + " faces"]))
    names = [n for rows in buckets for n, _, _ in rows]
    assert len(names) == len(set(names)) == len(parts) == 231
    for i, (group, (kind, _)) in enumerate(zip(buckets, layout.modules), 1):
        label = f"Rack {i:02d} {kind}"
        faces = []
        vertices = []
        count = 0
        for _, v, f in group:
            faces.append(f + count)
            vertices.append(v)
            count += len(v)
        scene[label + " vertices"] = np.concatenate(vertices).astype("f")
        scene[label + " faces"] = np.concatenate(faces).astype(np.int32)
    assert {k for k in scene if k.startswith("Rack ")} == expected
    np.savez_compressed(target, **scene)


def run():
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    out = OUT / "simulation/scanner"
    out.mkdir(parents=True, exist_ok=False)
    mesh = out / "scene.npz"
    batch = DEST / "acquisition"
    if (
        check_installed(batch) != 32
        or digest(MESH) != json.loads((batch / "enrollment.json").read_bytes())["scene"]
    ):
        raise ValueError("scanner or transmission reference differs")
    prepare(layout, mesh)
    screen_scene(layout, mesh, batch, out)
    verify_scene(layout, mesh, batch, out)
    print((out / "readback.json").read_text())


def clearance_witness():
    import fcl
    from assembly_scan.scan_motion.carriage_camera_release import HEAD, save
    from assembly_scan.scan_motion.carriage_camera_installation import install
    from assembly_scan.scan_motion.carriage_camera_trial import Bench
    from assembly_scan.scan_motion.carriage_cell import TRIM_ALLOWANCE
    from assembly_scan.scan_motion.carriage_route import DT

    batch = DEST / "acquisition"
    folder = OUT / "simulation/scanner"
    machine = Bench(folder / "scene.npz", HEAD)
    install(machine, json.loads((batch / "fixture.json").read_bytes()), batch)
    trajectory = np.load(batch / "positions.npy", mmap_mode="r")
    t = 140102
    state = trajectory[t]
    gaps = machine.machine.gaps(state, cap=10)
    _, _, angles, base, rotation = machine.machine.split(state)
    _, flange = machine.machine.layout.frames(angles)
    head = machine.machine.cell.head.obj
    head.setTransform(
        fcl.Transform(
            rotation @ flange[:3, :3],
            base + rotation @ (flange[:3, 3] + 65 * flange[:3, 2]),
        )
    )
    pairs = [
        (
            fcl.distance(w.obj, head, fcl.DistanceRequest(), fcl.DistanceResult())
            - TRIM_ALLOWANCE,
            w.names[0],
        )
        for w in machine.machine.cell.walls
    ]
    gap, name = min(pairs)
    assert abs(gap - gaps["head"]) < 1e-9 and gap < 3
    motion = json.loads((batch / "motion.json").read_bytes())
    exposure = next(sh for sh in motion["shutters"] if sh["site"] == "8-3/socket")
    shutter_tick = round(exposure["time_s"] / DT)
    at_shutter = machine.machine.gaps(trajectory[shutter_tick], cap=10)
    obj = min(at_shutter, key=at_shutter.get)
    assert at_shutter[obj] < 3
    save(
        folder / "clearance-witness.json",
        dict(
            required_mm=3,
            trajectory_sha256=digest(batch / "positions.npy"),
            scene_sha256=digest(folder / "scene.npz"),
            transfer=dict(tick=t, scanner="head", stationary=name, clearance_mm=gap),
            shutter=dict(
                site=exposure["site"],
                tick=shutter_tick,
                scanner=obj,
                clearance_mm=at_shutter[obj],
            ),
        ),
    )


async def reject():
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    batch = DEST / "acquisition"
    guard = ScannerCommissioning(
        layout,
        MESH,
        batch,
        (DEST / "enrollment-pin.txt").read_text().strip(),
        mounted=mounted(MESH, BASE),
    )
    folder = OUT / "simulation/reference-enrollment"
    folder.mkdir(parents=True, exist_ok=False)
    return await held(
        SimpleNamespace(
            output=folder, slide="holdout", local_model="claude-sonnet-5-5"
        ),
        layout,
        guard,
        reason_prefix="scanner and pickup arm identities differ",
        decision=cli_choice,
    )


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--old-enrollment", action="store_true")
    p.add_argument("--clearance-witness", action="store_true")
    args = p.parse_args()
    if args.clearance_witness:
        clearance_witness()
        raise SystemExit(0)
    if args.old_enrollment:
        raise SystemExit(0 if asyncio.run(reject()) else 1)
    run()
