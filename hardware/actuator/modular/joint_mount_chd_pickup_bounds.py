"""Measure source solid bounds for the installed wrist and foundation sweep."""

import json
import numpy as np
from cad import location
from kit import Layout
from joint_mount_chd_installed_bom import mount
from joint_mount_chd_installed_fasteners import parts, BASE, OUT
from joint_mount_chd_swept_cable import chain


def box(s):
    b = s.BoundingBox()
    return [b.xmin, b.ymin, b.zmin], [b.xmax, b.ymax, b.zmax]


def run():
    audit = json.loads((OUT / "assembly-audit.json").read_bytes())
    frames = chain(Layout.read(BASE / "layout.json"), np.deg2rad([audit["pose_deg"]]))
    added = set(audit["added"])
    bounds = {}
    fixed = {}
    for name, (s, _) in parts(OUT / "installed-arm.step").items():
        i, moving = mount(name)
        if i:
            group = f"{i - 1}-" + ("output" if moving else "fixed")
            shape = s.moved(location(frames[group][0]).inverse)
            bounds[name] = dict(group=group, box=box(shape))
        elif name in added:
            fixed[name] = box(s)
    assert len(fixed) == 17 and len(bounds) == 283
    (OUT / "motion-bounds.json").write_text(
        json.dumps(dict(foundation=fixed, rigid=bounds), indent=2) + "\n"
    )


if __name__ == "__main__":
    run()
