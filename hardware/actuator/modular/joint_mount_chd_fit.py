"""Check the exported CHD joint against the existing indexed manufacturing solids."""

from hashlib import sha256
from itertools import product
import json
import math
import cadquery as cq
import numpy as np
from cad import OUT as STOCK, disc, location
from check_fit import overlap
from kit import EXITS, transform
from joint_mount_chd_adapter import OUT


def run(folder=OUT, extra=None):
    files = {
        "CHD joint": folder / "joint.step",
        "FHA joint": STOCK / "post-mount/joint.step",
        "link": STOCK / "link.step",
        "elbow": STOCK / "elbow.step",
    }
    if extra:
        files.update(extra)
    window = cq.Solid.makeBox(180, 180, 22, cq.Vector(-90, -90, -11))
    inlet, outlet = {}, {}
    for name, path in files.items():
        body = cq.importers.importStep(str(path)).val()
        section = "joint" if name.endswith("joint") else name
        inlet[name] = body.intersect(window)
        outlet[name] = body.moved(location(np.linalg.inv(EXITS[section]))).intersect(
            window
        )
    mates = []
    for parent, child in product(files, repeat=2):
        if "CHD joint" not in (parent, child):
            continue
        for clock in (0, 90, 180, 270):
            incoming = inlet[child].moved(location(transform(roll_z=clock)))
            volume = overlap(incoming, outlet[parent])
            assert volume < 1e-5, (parent, child, clock, volume)
            mates.append(
                dict(parent=parent, child=child, clock_deg=clock, overlap_mm3=volume)
            )
    controls = {}
    for name, frame in [
        ("offset_1mm", transform(x=1)),
        ("clock_45deg", transform(roll_z=45)),
    ]:
        amount = overlap(outlet["CHD joint"], inlet["link"].moved(location(frame)))
        assert amount > 1
        controls[name] = amount
    for angle in (45, 135, 225, 315):
        xy = tuple(
            40
            * np.array([math.cos(math.radians(angle)), math.sin(math.radians(angle))])
        )
        assert overlap(inlet["CHD joint"], disc(3.15, 0, 10, xy)) < 1e-5
        assert overlap(outlet["CHD joint"], disc(2.45, -8, 8, xy)) < 1e-5
    (folder / "mate-readback.json").write_text(
        json.dumps(
            dict(
                sha256={
                    n: sha256(f.read_bytes()).hexdigest() for n, f in files.items()
                },
                mates=mates,
                negative_control_overlap_mm3=controls,
            ),
            indent=2,
        )
        + "\n"
    )
    print(len(mates), controls, flush=True)


if __name__ == "__main__":
    run()
