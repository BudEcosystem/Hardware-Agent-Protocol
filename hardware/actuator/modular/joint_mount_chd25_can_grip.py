"""Build a single-channel post clamp for a CFROBOT8.PLUS.022 fit coupon."""

import csv
import json
import cadquery as cq
from joint_mount_chd_power_clamp import build, liner, disc, Z0, Z1, SPLIT
from joint_mount_chd_installed_fasteners import ARM, parts, intersects
from joint_mount_chd25_power_spans import DEST

OUT = DEST / "can-grip-trial"
OD = 9.5
EXTENSION = 26.0
CAN_SPLIT = SPLIT + EXTENSION
SOURCE = "https://www.igus.eu/flexible-cable/news/cfrobot8-plus-with-360-degree-torsion"


def run():
    OUT.mkdir(exist_ok=True)
    old = parts(ARM / "installed-clamp.step")
    old_sample = disc(OD / 2, Z0, Z1 - Z0, (5, SPLIT))
    original_overlap = sum(
        intersects(old_sample, old[n][0]) for n in ("bridge", "jacket-cap")
    )
    assert original_overlap > 1.0
    new = build(
        channels=(0,),
        metal_radius=6,
        jacket_radius=OD / 2,
        pocket_depth=7.0,
        extension=EXTENSION,
    )
    sample = disc(OD / 2, Z0 - 3, Z1 - Z0 + 6, (0, CAN_SPLIT))
    clearance = min(sample.distance(new[n][0]) for n in ("bridge", "jacket-cap"))
    assert abs(clearance - 1.25) < 1e-5
    assert all(intersects(s, sample) < 1e-5 for s, _ in new.values())
    assembly = cq.Assembly()
    for name, (shape, _) in new.items():
        assembly.add(shape, name=name)
    assembly.add(sample, name="nominal-cable-gauge")
    target = OUT / "single-can-grip.step"
    assembly.export(str(target))
    assert len(cq.importers.importStep(str(target)).val().Solids()) == len(new) + 1
    for name, shape in [
        ("single-can-bridge", new["bridge"][0]),
        ("single-can-cap", new["jacket-cap"][0]),
        ("single-can-liner-free", liner(4.65, (0,), 7.0).translate((0, EXTENSION, 0))),
    ]:
        cq.exporters.export(shape, str(OUT / (name + ".step")))
        solid = cq.importers.importStep(str(OUT / (name + ".step"))).val()
        assert solid.isValid() and len(solid.Solids()) == 1
        if name.endswith("free"):
            flat = solid.rotate((0, 0, 0), (1, 0, 0), 90)
            flat.translate((0, 0, -flat.BoundingBox().zmin)).exportStl(
                str(OUT / (name + "-fit.stl"))
            )
    with (OUT / "coupon-bom.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["item", "per coupon", "specification"])
        w.writerows(
            [
                ["bridge", 1, "single-can-bridge.step, machined 6061-T6"],
                ["jacket cap", 1, "single-can-cap.step, machined 6061-T6"],
                [
                    "liner half",
                    2,
                    "single-can-liner-free.step, trial elastomer; select material and measure grip and jacket deformation",
                ],
                ["post cap", 2, "same as installed power grip, two M4 tapped holes"],
                ["M4 x 25", 4, "existing post-cap socket screw geometry"],
                ["M4 x 16", 2, "existing jacket-cap socket screw geometry"],
                [
                    "cable sample",
                    1,
                    "igus CFROBOT8.PLUS.022, verify delivered jacket and supplier limits",
                ],
            ]
        )
    (OUT / "fit.json").write_text(
        json.dumps(
            dict(
                cable="CFROBOT8.PLUS.022",
                cable_od_mm=OD,
                source=SOURCE,
                previous_metal_interference_mm3=original_overlap,
                new_metal_clearance_mm=clearance,
                free_liner_bore_mm=9.30,
                nominal_installed_liner_bore_mm=OD,
                coupon_step_solids=len(new) + 1,
                nominal_grip_mass_kg=sum(
                    s.Volume() * rho * 1e-9 for s, rho in new.values()
                ),
                datasheet="https://igus.widen.net/s/ncjlfdgqnw/de_datenblatt_chainflex_cfrobot8.plus",
                min_moving_bend_multiple_od=10,
                nominal_impedance_ohm=120,
                cable_mass_kg_per_m=0.103,
                bench_measurements=0,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
