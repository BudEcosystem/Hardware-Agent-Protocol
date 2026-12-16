"""Common placement geometry for the TA90-A CAD assemblies."""

import math
import numpy as np
from kit import BOLT_R, transform


def centers(count, radius, phase):
    for i in range(count):
        phi = math.radians(phase + 360 * i / count)
        yield (radius * math.cos(phi), radius * math.sin(phi), 0.0)


def moving_joint_part(name):
    return name.startswith(("rotor-", "CHD-rotor")) or name == "joint-key"


def placement(layout, pose, stock, station_families=None):
    frames, tcp = layout.frames(pose)
    views = {}
    for exploded in (False, True):
        angles = iter(pose)
        delta = np.zeros(3)
        pieces = []
        for i, ((kind, _), frame) in enumerate(
            zip(layout.modules, frames, strict=True), 1
        ):
            T = frame.copy()
            if exploded and i > 1:
                delta += T[:3, 2] * 70
            T[:3, 3] += delta
            spin = T @ transform(roll_z=next(angles)) if kind == "joint" else T
            selected = station_families[i - 1] if station_families is not None else kind
            for key in stock:
                family, name = key.split("/")
                if family != selected:
                    continue
                moving = moving_joint_part(name)
                pieces.append(
                    (f"{i:02}-{kind}-{name}", key, (spin if moving else T).tolist())
                )
            if i > 1:
                for j, (x, y, _) in enumerate(centers(4, BOLT_R, 45), 1):
                    seam = T @ transform(x=x, y=y, z=-31.5 if exploded else 0)
                    for p in ("screw", "washer"):
                        pieces.append(
                            (f"seam-{i - 1}-{j}-{p}", "seam/" + p, seam.tolist())
                        )
        tip = tcp.copy()
        tip[:3, 3] += delta + tip[:3, 2] * (65 if exploded else 0)
        if "tool/socket" in stock:
            pieces.append(("Terminal socket", "tool/socket", tip.tolist()))
        views["exploded" if exploded else "assembled"] = pieces
    return views
