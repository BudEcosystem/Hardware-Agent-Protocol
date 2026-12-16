"""Publish the installed arrangement, free lengths, reference bends and load results."""

import json
from pathlib import Path
from hashlib import sha256
import numpy as np
from matplotlib import pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from joint_mount_chd25_can_spans import WORK, DATA, RADIUS, path
from joint_mount_chd25_power_drawing import table


def run():
    def get(stem):
        return json.loads((WORK / (stem + ".json")).read_bytes())

    route = get("full-span-design")
    mounts = get("grip-replay")
    replay = get("span-replay")
    loads = get("combined-static-loads")
    cad = get("span-cad")
    critical = get("span-critical-cad")
    assert (
        cad["focus"]["step_sha256"]
        == sha256((WORK / "six-axis-dc-can.step").read_bytes()).hexdigest()
    )
    for v in [*cad.values(), *critical.values()]:
        assert not v["intersections_mm3"]
    length = []
    elements = []
    for j, r in enumerate(route["rows"]):
        a, b = mounts["placements"][j : j + 2]
        length.append(
            [
                f"J{j + 1}–J{j + 2}",
                int(r[0]),
                a["clock_deg"],
                a["shift_z_mm"] + 75,
                b["clock_deg"],
                b["shift_z_mm"] + 57,
            ]
        )
        pts = path(j, mounts, np.array([0.0]), r, 2)[0][0]
        parts = []
        for k in range(7):
            x, m, y = pts[k * 2 : k * 2 + 3]
            if k % 2:
                u, v = m - x, y - x
                normal = np.cross(u, v)
                normal /= np.linalg.norm(normal)
                center = x + np.linalg.solve(
                    np.stack([2 * u, 2 * v, normal]), [u @ u, v @ v, 0]
                )
                np.testing.assert_allclose(
                    np.linalg.norm(np.stack([x, m, y]) - center, axis=1),
                    RADIUS,
                    atol=1e-6,
                )
                L = 2 * RADIUS * np.arcsin(np.linalg.norm(v) / (2 * RADIUS))
            else:
                L = np.linalg.norm(y - x)
            parts.append(L)
            elements.append(
                [
                    j + 1,
                    j + 2,
                    k + 1,
                    "arc" if k % 2 else "line",
                    round(L, 5),
                    *[round(float(d), 6) for d in np.r_[x, m, y]],
                ]
            )
        assert abs(sum(parts) - r[0]) < 1e-4
    table(
        WORK / "free-span-arrangement.csv",
        [
            "span",
            "outside grips mm",
            "source clock deg",
            "source local exit Z mm",
            "target clock deg",
            "target local entry Z mm",
        ],
        length,
    )
    table(
        WORK / "park-bend-coordinates.csv",
        [
            "from joint",
            "to joint",
            "element",
            "geometry",
            "length mm",
            *[f"{s} {a} mm" for s in ("start", "mid", "end") for a in "XYZ"],
        ],
        elements,
    )

    observations = []
    for j, r in enumerate(route["rows"], 1):
        span = f"J{j}–J{j + 1}"
        for item, target, unit, condition in (
            ("length between grip faces", r[0], "mm", "Reference park"),
            (
                "minimum inside bend radius",
                95.0,
                "mm",
                "Record minimum over the entire motion with delivered 9.5 mm cable; verify supplier criterion for actual jacket",
            ),
            (
                "jacket diameter",
                "",
                "mm",
                "Measure several sections before installation",
            ),
            (
                "minimum jacket-to-jacket gap",
                "",
                "mm",
                "Include approach, loaded turn, withdrawal, park and reversal",
            ),
            (
                "minimum jacket-to-hardware gap",
                "",
                "mm",
                "Observe complete arm travel and check near connector tails",
            ),
            (
                "slip at upstream grip",
                "",
                "mm",
                "Mark the jacket and record before and after the intended cycle duty",
            ),
            (
                "drive-node error counters",
                "",
                "count",
                "With complete terminated trunk and site drive switching; log temperature and bitrate",
            ),
        ):
            observations.append([span, item, target, unit, condition, "", "", ""])
    table(
        WORK / "first-article-measurements.csv",
        [
            "span",
            "measurement",
            "reference or supplier minimum",
            "unit",
            "test condition",
            "observed",
            "instrument or trace file",
            "operator and date",
        ],
        observations,
    )

    def page(pdf, title, sub):
        fig = plt.figure(figsize=(11.69, 8.27))
        fig.text(0.06, 0.925, title, fontsize=23, color="#153a45", weight="bold")
        fig.text(0.06, 0.88, sub, fontsize=11, color="#385863")
        return fig

    def finish(fig, pdf):
        pdf.savefig(fig)
        plt.close(fig)

    with PdfPages(WORK / "six-axis-can-build.pdf") as pdf:
        fig = page(
            pdf,
            "Six-axis power and CAN assembly",
            "CHD-25 microscope workcell   /   Seated focus   /   558 modeled solids",
        )
        ax = fig.add_axes([0.02, 0.06, 0.66, 0.77])
        ax.imshow(plt.imread(WORK / "six-axis-dc-can.png"))
        ax.axis("off")
        for i, (title, txt) in enumerate(
            [
                (
                    "Five articulated spans",
                    "Blue cable runs between the six\npost-mounted grips. The other colors\nidentify the existing DC branches.",
                ),
                (
                    "4.594 m outside the grips",
                    "The free lengths exclude material in\nthe grips, connector tails and the\ncabinet-to-J1 run.",
                ),
                (
                    "First article",
                    "Build and measure a representative\nspan. The modeled curves assume\ncontrolled shape throughout motion.",
                ),
            ]
        ):
            y = 0.72 - 0.215 * i
            fig.text(0.68, y, title, fontsize=14, weight="bold")
            fig.text(0.68, y - 0.045, txt, fontsize=11, va="top", linespacing=1.4)
        finish(fig, pdf)
        fig = page(
            pdf,
            "Grip positions and free lengths",
            "Dimensions in mm   /   Cable jacket Ø9.5   /   Three circular bends per span at R100 centerline",
        )
        ax = fig.add_axes([0.07, 0.49, 0.86, 0.32])
        ax.axis("off")
        tab = ax.table(
            cellText=length,
            colLabels=[
                "Span",
                "Free length",
                "Source clock °",
                "Source exit Z",
                "Target clock °",
                "Target entry Z",
            ],
            loc="center",
            cellLoc="center",
        )
        tab.auto_set_font_size(False)
        tab.set_fontsize(11)
        tab.scale(1, 1.7)
        notes = [
            "Set each clock from the stator input frame. The unclocked bore is centered at local X = 0, Y = 90.",
            "The final two columns give the entry into the downstream grip. Verify direction against the STEP before dressing.",
            "Use park-bend-coordinates.csv at zero joint angles. Coordinates for each span use its upstream stator frame.",
            "Each arc has three ordered points. Each straight joins its listed start and end. Fit the 95.25 mm inside-radius gauge.",
            "Mark the required free length between grip faces. Measure extra material for each termination on the actual arm.",
        ]
        for i, t in enumerate(notes):
            fig.text(0.07, 0.405 - 0.057 * i, t, fontsize=10.5)
        finish(fig, pdf)
        fig = page(
            pdf,
            "Simulated clearance and holding load",
            "Recorded microscope motions   /   Prescribed cable shapes   /   Rigidly mounted base",
        )
        y = 0.77
        for name in ("installed live-agent campaign", "earlier motion regression"):
            ev = replay["samples"][name]
            c = ev["cable pairs"]
            h = ev["hardware envelope"]
            fig.text(0.07, y, name.capitalize(), fontsize=14, weight="bold")
            fig.text(
                0.07,
                y - 0.055,
                f"{c['positive_lower']:,} of {c['samples']:,} sampled poses clear. CAN-to-cable lower bound {c['min_lower_mm']:.2f} mm. "
                f"CAN-to-selected-hardware lower bound {h['min_lower_mm']:.2f} mm.",
                fontsize=10.5,
            )
            y -= 0.16
        fig.text(
            0.07,
            0.44,
            "Combined static holding demand by axis, including a 10 N tool force",
            size=13,
            weight="bold",
        )
        fig.text(
            0.07,
            0.383,
            "     ".join(
                f"J{i + 1}   {t:.2f} Nm"
                for i, t in enumerate(loads["combined_holding_with_10N_sphere_nm"])
            ),
            size=12,
        )
        fig.text(
            0.07,
            0.302,
            f"CAN spans and grips add {loads['can_free_mass_kg'] + loads['six_grips_kg']:.3f} kg. DC and CAN together add up to "
            f"{loads['dc_plus_can_base_moment_nm']:.2f} Nm of overturning moment at the sampled stops.",
            size=10.5,
        )
        fig.text(
            0.07,
            0.218,
            "The earlier 0.713 mm DC-to-DC margin still governs the modeled electrical loom. Measure jacket position, grip slip,\n"
            "torsion and sag over repeated cycles. Complete the cabinet tail, drive mates and strain relief before energized testing.\n"
            "Connector mass, elastic drag, braking and transient loading require physical qualification.",
            size=11,
            linespacing=1.45,
            va="top",
        )
        finish(fig, pdf)
    (WORK / "README.md").write_text(
        Path(__file__).with_name("chd25-can-arrangement.md").read_text()
    )
    print("Published five free lengths and", len(elements), "park path elements.")


if __name__ == "__main__":
    run()
