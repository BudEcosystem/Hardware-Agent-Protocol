"""Build the body-frame native solids used by the distal cable motion screen."""

import json
import cadquery as cq
import numpy as np

from cad import clock_pin, elbow, link, location
from joint_mount_chd_arm import placement
from joint_mount_chd_adapter import build
from joint_mount_chd_power_clamp import build as clamp_parts
from joint_mount_chd_cable_spans import BASE, OUT
from joint_mount_chd_distal_cable import SELECTED
from kit import EXITS, Layout, ROOT, transform
from seam_service_cad import seated

DEST = OUT / "motion"


def stock():
    layout = Layout.read(BASE / "layout.json")
    zero = [0.0] * layout.axes
    frames, tcp = layout.frames(zero)
    parts = {"joint/" + name: solid for name, (solid, _) in build().items()}
    for name, fn in [("elbow", elbow), ("link", link)]:
        parts[name + "/" + name] = fn()
        parts[name + "/key"] = clock_pin().moved(location(EXITS[name]))
    parts["seam/screw"], parts["seam/washer"] = sorted(
        seated().Solids(), key=lambda s: s.Volume(), reverse=True
    )
    parts["tool/socket"] = cq.importers.importStep(
        str(ROOT / "workcell/direct_access/mechanical/pickup.step")
    ).val()
    for name, key, placed in placement(layout, zero, parts)["assembled"]:
        if key == "tool/socket":
            index = len(frames)
            base = tcp
        else:
            index = (
                int(name.split("-")[1])
                if key.startswith("seam/")
                else int(name[:2]) - 1
            )
            base = frames[index]
        spin = (
            key.startswith(("joint/rotor-", "joint/CHD-rotor"))
            or key == "joint/joint-key"
        )
        group = f"{index}-{'output' if spin else 'fixed'}"
        yield group, name, parts[key].moved(location(np.linalg.inv(base) @ placed))
    for i, (kind, _) in enumerate(layout.modules):
        if kind == "joint":
            for name, (part, _) in clamp_parts().items():
                clock = SELECTED.clock if i == 10 else 0
                yield (
                    f"{i}-fixed",
                    f"clamp-{i}-{name}",
                    part.moved(location(transform(roll_z=90 * clock))),
                )


def run():
    DEST.mkdir(exist_ok=True)
    bounds = []
    for group, name, solid in stock():
        b = solid.BoundingBox()
        bounds.append(
            dict(
                group=group,
                name=name,
                low=[b.xmin, b.ymin, b.zmin],
                high=[b.xmax, b.ymax, b.zmax],
            )
        )
    assert len(bounds) == 279
    (DEST / "body-bounds.json").write_text(json.dumps(bounds, indent=2) + "\n")


if __name__ == "__main__":
    run()
