"""AX01–08 anchored reaction stay, mm in the production cartridge frame."""

from pathlib import Path
import importlib.util
import math
import cadquery as cq

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "condenser_cq", HERE.parent / "remote-linkage/condenser/solids.py"
)
parent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parent)
box, cylinder, yz = parent.box, parent.cylinder, parent.yz_profile


def long_fork():
    pad = box(-7.0, 7.0, -51.05, -37.8, 1, 6).cut(box(-3.8, 3.8, -48.85, -36, 0, 7))
    contour = [
        (-39.9, 1),
        (-37.7, 1),
        (-25.5, 17.9),
        (-23.7, 20.95),
        (-23.65, 26.35),
        (-28.8, 26.35),
        (-28.8, 20.9),
        (-41.7, 6),
        (-47.9, 6),
        (-47.9, 1),
    ]
    # Space between the parallel ribs admits the pre-existing captive guide.
    ribs = [yz(a, b, contour) for a, b in ((-7, -3.80), (3.80, 7))]
    saddle = box(-9.45, 9.45, -29, -23.15, 20.92, 26.72)
    all_parts = pad.fuse(*ribs, saddle).clean()
    all_parts = all_parts.cut(cylinder(26.03, 40, (0, 0, 0)))
    for x in (-6.65, 6.65):
        # Common plane at Y-28; seat Ø4.18 accepts full socket envelope.
        all_parts = all_parts.cut(cylinder(2.09, 9, (x, -37, 24), (0, 1, 0)))
        all_parts = all_parts.cut(cylinder(1.12, 12, (x, -31, 24), (0, 1, 0)))
    return all_parts.clean()


def keyed_plate():
    stock = box(-9.15, 9.15, -24.5, -20.25, 21.66, 26.62)
    # Front two horizontal flanges capture the original 1.8 mm floor from
    # both sides. The broad integral tongue carries XY force on either flank.
    key = box(-7.25, 7.25, -22.25, -17.90, 18.69, 22.18)
    lips = [
        box(-9.10, 9.10, -21.05, -18.0, z0, z1)
        for z0, z1 in ((18.64, 19.46), (21.44, 22.23))
    ]
    part = stock.fuse(key, *lips).clean()
    # Upper shell contact at R23.80. The lower edge of the native case is
    # tapered. Limit lower radius to protect the shell and removable bezel.
    part = part.intersect(cylinder(23.80, 10, (0, 0, 18)))
    lower = box(-12, 12, -26, -16, 17.8, 20.72).cut(cylinder(22.97, 4, (0, 0, 17.4)))
    part = part.cut(lower)
    for x in (-6.65, 6.65):
        part = part.cut(cylinder(1.02, 12, (x, -28, 24), (0, 1, 0)))
    return part.clean()


def service_key():
    # A single hardened tool-steel blank. Local Z=0 is the tip for this piece.
    tip = cq.Workplane("XY").polygon(6, 1.49 / math.cos(math.pi / 6)).extrude(3.2).val()
    body = (
        cq.Workplane("XY", origin=(0, 0, 3.2))
        .circle(4.8)
        .extrude(6.0)
        .edges("%CIRCLE")
        .chamfer(0.22)
        .val()
    )
    return tip.fuse(body).clean()


if __name__ == "__main__":
    dest = HERE / "cad"
    dest.mkdir(exist_ok=True)
    for name, part in {
        "S1-long-fork": long_fork(),
        "S2-keyed-nutplate": keyed_plate(),
        "T1-thumb-key": service_key(),
    }.items():
        assert part.isValid() and len(part.Solids()) == 1
        for extension in ("step", "stl"):
            cq.exporters.export(
                part,
                str(dest / (name + "." + extension)),
                tolerance=0.012,
                angularTolerance=0.07,
            )
