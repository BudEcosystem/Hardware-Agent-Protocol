"""Bind all four stationary guides to a fresh digital scanner acquisition and replay."""

import argparse
from hashlib import sha256
import json
from shutil import copyfile
import numpy as np

from assembly_scan.scan_motion.carriage_camera_release import HEAD, capture, verify
from joint_mount_commission import mounted
from joint_mount_guide_study import OUT
from joint_mount_motion import BUILD
from kit import transform
from pickup_dimensions import RADIUS

BASE = BUILD / "depth-check/commissioning"
MESH = BUILD / "scanner-route/scene.npz"
SOURCE = BASE / "acquisition"
DEST = OUT / "scanner"
NAMES = (
    "yoke",
    "liner",
    "round-dowel",
    "diamond-dowel",
    *(f"screw-{i}" for i in range(1, 5)),
)


def guide_parts():
    stations = json.loads((SOURCE / "fixture.json").read_bytes())["stations"]
    with np.load(OUT / "station-mesh.npz") as mesh:
        for station, angle in stations.items():
            world = transform(roll_z=angle) @ transform(x=RADIUS)
            for part in NAMES:
                name = f"Guide {station} {part}"
                yield (
                    name + " vertices",
                    (mesh[part + "_v"] @ world[:3, :3].T + world[:3, 3]).astype(
                        np.float32
                    ),
                )
                yield name + " faces", mesh[part + "_f"]


def check_installed(batch):
    original = json.loads((SOURCE / "enrollment.json").read_bytes())
    if (
        sha256((SOURCE / "installation.npz").read_bytes()).hexdigest()
        != original["installation.npz"]
    ):
        raise ValueError("reference transmission changed")
    if (SOURCE / "routing.json").read_bytes() != (batch / "routing.json").read_bytes():
        raise ValueError("shaft route changed")
    with (
        np.load(SOURCE / "installation.npz") as old,
        np.load(batch / "installation.npz") as installed,
    ):
        added = dict(guide_parts())
        if set(installed) != set(old) | set(added) or not all(
            np.array_equal(installed[k], old[k]) for k in old
        ):
            raise ValueError("guide installation differs from fixed reference material")
        if any(not np.array_equal(installed[k], v) for k, v in added.items()):
            raise ValueError("guide geometry or mounting transform differs")
    return len(added) // 2


def run(replay):
    setup = mounted(MESH, BASE)
    fixture = DEST / "transmission"
    batch = DEST / "acquisition"
    pinfile = DEST / "enrollment-pin.txt"
    if not replay:
        fixture.mkdir(parents=True, exist_ok=False)
        copyfile(SOURCE / "routing.json", fixture / "routing.json")
        with np.load(SOURCE / "installation.npz") as original:
            np.savez_compressed(
                fixture / "installation.npz",
                **{k: original[k] for k in original},
                **dict(guide_parts()),
            )
        check_installed(fixture)
        capture(
            MESH,
            batch,
            SOURCE / "program.json",
            HEAD / "station-angles.json",
            fixture,
            SOURCE / "portal.json",
            SOURCE,
            mounted=setup,
            pin_record=pinfile,
        )
    count = check_installed(batch)
    pin = pinfile.read_text().strip()
    result = verify(MESH, batch, pin, repeat_sweep=True, mounted=setup)
    # An installation without the four guides must fail the same geometry check.
    try:
        check_installed(SOURCE)
    except ValueError as exc:
        refusal = str(exc)
    else:
        raise ValueError("baseline fixture accepted as guided")
    result.update(
        guide_solids=count,
        baseline_geometry_refusal=refusal,
        guide_step_sha256=sha256(
            (OUT / "guided-station.step").read_bytes()
        ).hexdigest(),
        station_mesh_sha256=sha256((OUT / "station-mesh.npz").read_bytes()).hexdigest(),
    )
    (DEST / "readback.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--replay", action="store_true")
    run(p.parse_args().replay)
