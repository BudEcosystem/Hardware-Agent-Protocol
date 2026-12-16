"""Compare the cable-weight calculation with native swept jacket volumes."""

import json
import numpy as np
from joint_mount_chd_root_cable import BASE, CLAMP, DEST
from joint_mount_chd_root_cad import assemble
from joint_mount_chd_swept_stock import stock
from kit import Layout, transform


def run():
    study = json.loads((DEST / "gravity-redistribution.json").read_bytes())
    q = np.load(CLAMP / "bench-motion/traces.npz")["q"]
    layout = Layout.read(BASE / "layout.json")
    solids = list(stock())
    result = []
    for tick in [
        0,
        int(q[:, 0].argmin()),
        int(q[:, 0].argmax()),
        study["witness"]["tick"],
    ]:
        pose = np.rad2deg(q[tick]).tolist()
        _, parts = assemble(solids, layout, pose)
        frames = layout.frames(pose)[0]
        total = np.zeros(3)
        mass = 0.0
        for tag, solid in parts.items():
            axis, lane, clock = (
                (8, 4, 0)
                if tag == "wrist"
                else (4, int(tag[-1]), 270)
                if tag.startswith("middle-")
                else (0, int(tag[-1]), 90)
            )
            # Convert a uniform circular jacket's native volume to equivalent cable mass.
            weight = solid.Volume() / (np.pi * (6.30 / 2) ** 2) * 0.060 / 1000
            grip = (
                frames[axis] @ transform(roll_z=clock) @ [10 * lane - 25, 64, 66, 1]
            )[:3]
            total += weight * np.array(solid.Center().toTuple()) + 0.018 * 0.060 * grip
            mass += weight + 0.018 * 0.060
        result.append(
            dict(tick=tick, kg=mass, routed_first_moment_kg_m=(total / 1000).tolist())
        )
    (DEST / "mass-cad-witnesses.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
