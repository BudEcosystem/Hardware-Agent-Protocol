"""Fabrication geometry and inspection dimensions of the two long tapered sleeves."""

import csv
import json
import math

import cadquery as cq
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

from check_fit import overlap
from harness_cad import CHANNELS, DEST, Z, axial, pieces
from harness_sleeve import installed_sleeve

OUT = DEST / "rack-d"


def main():
    cfg = json.loads((OUT / "installation.json").read_text())
    carrier = pieces()
    specs = {}
    with PdfPages(OUT / "sleeve-sections.pdf") as pdf:
        for (x, r), branch in zip(CHANNELS, ("motor", "feedback")):
            label = f"J5-{branch}"
            profile = installed_sleeve(cfg, label)
            stations = profile.section
            outer = axial(x, 212, Z, r + 1.5, 12)
            expected = math.pi * 12 * ((r + 1.5) ** 2 - r**2)
            for (a, wall_a), (b, wall_b) in zip(stations, stations[1:]):
                ra, rb = r + wall_a, r + wall_b
                cone = cq.Solid.makeCone(
                    ra, rb, b - a, cq.Vector(x, 224 + a, Z), cq.Vector(0, 1, 0)
                )
                outer = outer.fuse(cone)
                expected += math.pi * (b - a) * ((ra**2 + ra * rb + rb**2) / 3 - r**2)
            solid = outer.cut(axial(x, 211, Z, r, profile.length_mm + 14)).clean()
            path = OUT / f"long-{branch}-sleeve.step"
            cq.exporters.export(solid, str(path))
            part = cq.importers.importStep(str(path)).val()
            assert part.isValid() and len(part.Solids()) == 1
            assert abs(part.Volume() - expected) < 0.001
            assert abs(part.BoundingBox().ylen - (profile.length_mm + 12)) < 1e-5
            interference = max(
                overlap(part, v)
                for key, (v, _) in carrier.items()
                if not (key.startswith("jacket-") and key.endswith("liner"))
            )
            assert interference < 1e-5
            qty = sum(n.endswith(branch) for n in cfg["sleeves"]["long_leads"])
            specs[branch] = dict(
                required=qty,
                bore_diameter_mm=2 * r,
                shank_length_mm=12,
                section=stations,
                volume_mm3=part.Volume(),
                trial_mass_g=part.Volume() * 0.00115,
                carrier_interference_mm3=interference,
            )
            fig, ax = plt.subplots(figsize=(11.7, 8.3))
            fig.subplots_adjust(bottom=0.45, top=0.83, left=0.09, right=0.94)
            ax.set_title(
                f"{branch.capitalize()} sleeve    |    Ø{2 * r} mm bore throughout",
                loc="left",
            )
            pos = [-12, 0, 0, *[s for s, _ in stations[1:]]]
            radii = [r + 1.5, r + 1.5, *[r + w for _, w in stations]]
            for sign in (1, -1):
                ax.fill_between(
                    pos,
                    [sign * r] * len(pos),
                    [sign * rr for rr in radii],
                    color="#649c98",
                )
                ax.plot(pos, [sign * rr for rr in radii], color="#266662")
                ax.axhline(sign * r, color="#266662", lw=0.7)
            ax.axvline(0, ls="--", color="#505b63", lw=0.8)
            ax.set_xlabel("Axial station from jacket clamp exit (mm)")
            ax.set_ylabel("Radius (mm, expanded scale)")
            ax.grid(alpha=0.2)
            fig.suptitle(
                f"TriAct    /    Rack D    /    {branch} cable strain relief",
                fontsize=18,
            )
            rows = [
                [-12, "captured shank", f"{2 * (r + 1.5):.2f}", "1.50"],
                *[
                    [f"{s:g}", t, f"{2 * (r + h):.2f}", f"{h:.2f}"]
                    for (s, h), t in zip(
                        stations, ("shoulder", "taper junction", "free lip")
                    )
                ],
            ]
            table = ax.table(
                cellText=rows,
                colLabels=[
                    "Station (mm)",
                    "Feature",
                    "Nominal OD (mm)",
                    "Nominal wall (mm)",
                ],
                bbox=[0, -0.84, 1, 0.55],
            )
            table.auto_set_font_size(False)
            table.set_fontsize(10)
            fig.text(
                0.09,
                0.095,
                "Nominal free geometry in mm. Linear taper between stations. Concentric bore. Inspect wall around the circumference.",
            )
            fig.text(
                0.09,
                0.065,
                "Characterize the molded sleeve on the purchased jacket. Material grade, fit, achievable lip tolerance and fatigue await the first article.",
            )
            pdf.savefig(fig)
            plt.close(fig)
    (OUT / "sleeve-cad.json").write_text(json.dumps(specs, indent=2) + "\n")
    with (OUT / "sleeve-bom.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "Branch",
                "Molding",
                "Quantity",
                "Installed leads",
                "Bore mm",
                "Free length mm",
            ]
        )
        for branch, r in (("motor", 6), ("feedback", 5)):
            for kind in ("short", "long"):
                leads = [
                    f"J{i}-{branch}"
                    for i in range(1, 7)
                    if (f"J{i}-{branch}" in cfg["sleeves"]["long_leads"])
                    == (kind == "long")
                ]
                writer.writerow(
                    [
                        branch,
                        kind,
                        len(leads),
                        " ".join(leads),
                        2 * r,
                        installed_sleeve(cfg, leads[0]).length_mm,
                    ]
                )


if __name__ == "__main__":
    main()
