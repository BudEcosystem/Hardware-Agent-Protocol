"""Bench packaging sheet and axial section derived from the assembled CAD faces."""

import json
from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.collections import LineCollection
import numpy as np

OUT = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
INK = "#193944"
BLUE = "#347180"
GOLD = "#ac7734"


def page(title, subtitle):
    f = plt.figure(figsize=(11.7, 8.3))
    f.text(0.065, 0.923, title, color=INK, fontsize=21, weight="bold")
    f.text(0.065, 0.878, subtitle, color=INK, fontsize=10)
    return f


def note(f, x, y, title, body):
    f.text(x, y, title, color=INK, weight="bold", fontsize=11)
    f.text(x, y - 0.026, body, color=INK, fontsize=9, va="top", linespacing=1.48)


def section(ax, assembly_mesh=None):
    plane = np.array([1, -1, 0]) / np.sqrt(2)
    along = np.array([1, 1, 0]) / np.sqrt(2)
    with np.load(assembly_mesh or OUT / "meshes.npz") as data:
        for key in data.files:
            suffix = " vertices" if assembly_mesh else "_v"
            if not key.endswith(suffix) or (assembly_mesh and not key.startswith("joint/")):
                continue
            name = key[:-len(suffix)]
            v = data[key]
            triangles = v[data[name + (" faces" if assembly_mesh else "_f")]]
            signed = triangles @ plane - 0.005
            keep = (signed.min(1) < 0) & (signed.max(1) > 0)
            p = triangles[keep]
            d = signed[keep]
            a, b = np.where(d * np.roll(d, -1, axis=1) < 0)
            t = d[a, b] / (d[a, b] - d[a, (b + 1) % 3])
            hit = p[a, b] + t[:, None] * (p[a, (b + 1) % 3] - p[a, b])
            lines = np.stack((hit @ along, hit[:, 2]), axis=1).reshape(-1, 2, 2)
            name = name.split("/")[-1]
            color = (
                BLUE
                if name == "stator-carrier"
                else GOLD
                if name == "rotor-adapter"
                else "#465557"
            )
            ax.add_collection(LineCollection(lines, colors=color, linewidths=1.15))
    ax.set(
        xlim=(-84, 84),
        ylim=(-11, 170),
        aspect="equal",
        xlabel="Transverse section coordinate (mm)",
        ylabel="Joint axial datum Z (mm)",
    )
    ax.grid(lw=0.35, alpha=0.35)
    ax.set_axisbelow(True)


def run():
    geom = json.loads((OUT / "geometry.json").read_bytes())
    static = json.loads((OUT / "static-loads.json").read_bytes())
    precision = json.loads((OUT / "adapter-precision.json").read_bytes())["envelope"]
    with PdfPages(OUT / "joint-review.pdf") as pdf:
        f = page(
            "Four-axis pickup with the CHD-20-100",
            "Four rotary joints, two straight links and five elbows at the reference focus insertion pose. The terminal socket is included.",
        )
        for x, file, title in [
            (0.05, "chd-arm", "Assembled pickup"),
            (0.515, "chd-exploded-arm", "All ten intermodule seams"),
        ]:
            ax = f.add_axes([x, 0.34, 0.44, 0.43])
            ax.imshow(plt.imread(OUT / (file + ".png")))
            ax.set_axis_off()
            ax.set_title(title, fontsize=12, color=INK)
        note(
            f,
            0.07,
            0.245,
            "Configured build",
            "227 physical pieces, with each commercial motor represented by two\nCAD envelopes. The STEP and Blender assembly contain 231 solids.\nBase anchors and tool attachment fasteners are installation items.",
        )
        note(
            f,
            0.535,
            0.245,
            "Reference pose",
            "Joint angles +62°, +36°, +18°, 0° use the recorded pickup kinematics.\nThe mounted motors and interface hardware are candidate geometry.\nPower wiring, brakes and actual connectors require engineering.",
        )
        pdf.savefig(f)
        plt.close(f)
        f = page(
            "NAxis CHD-20-100 in the TriAct joint",
            "Bench packaging study   •   160 mm face-to-face   •   48 V actuator   •   Three moving primitive types",
        )
        for i, (file, title) in enumerate(
            [("assembled", "Indexed rotary joint"), ("exploded", "Assembly order")]
        ):
            ax = f.add_axes([0.058 + i * 0.465, 0.295, 0.445, 0.535])
            ax.imshow(plt.imread(OUT / (file + ".png")))
            ax.set_axis_off()
            ax.set_title(title, color=INK, fontsize=11)
        note(
            f,
            0.068,
            0.241,
            "Retain the indexed faces",
            "Existing input plate, four posts and diamond pin. Machine the ribbed\nstator carrier and output adapter. Install and torque all eight stator\nscrews before fitting the output adapter.",
        )
        note(
            f,
            0.535,
            0.241,
            "Power and harness",
            "The motor envelope uses the catalog exterior. Verify rear connector\ngeometry, assembled plug passage, cable twist, power-off retention\nand mounting fits against the actual supplier unit.",
        )
        f.text(
            0.068,
            0.051,
            "Bench drawing   /   Candidate configuration   /   Dimensions in mm",
            fontsize=9,
            color=INK,
        )
        pdf.savefig(f)
        plt.close(f)
        f = page(
            "Mounting datums and inspection",
            "Nominal section through two post axes and two stator screws. Confirm register fits, motor clocking and thread tolerances before machining.",
        )
        section(f.add_axes([0.065, 0.14, 0.43, 0.68]))
        note(
            f,
            0.545,
            0.776,
            "Stator datum at Z132",
            "Ø73.10 register × 1.50 deep on catalog Ø73 body. Carrier ID Ø55.40\nclears Ø55 shoulder. Eight Ø3.40 through holes on Ø62 PCD at 45°\nintervals. M3 × 12 screws seat at Z139 with 5 mm engagement.",
        )
        note(
            f,
            0.545,
            0.580,
            "Rotor datum at Z136.50",
            "Ø36.08 register × 1.10 deep on Ø36 rotor. Eight Ø4.50 through\nholes on Ø27 PCD, phased 22.5° from a stator hole. Ø7.60 head\npockets end at Z150.50. M4 × 20 screws engage 6 mm.",
        )
        note(
            f,
            0.545,
            0.384,
            "Carrier and common interfaces",
            "Four Ø16 bosses on Ø136 PCD at 45°, seated at Z107. Four 6 mm\nwide × 15 mm deep ribs run from R37.5 to R65. Output face at Z160\nretains the Ø48 pilot and existing four-position register.",
        )
        note(
            f,
            0.545,
            0.189,
            "Assembly inspection",
            "Verify blind-thread clearance and unobstructed access with the\nactual fasteners. Gauge the coaxial cable path. The smaller catalog\nthrough-bore is Ø10. Check separate plug, bend and connector space.",
        )
        pdf.savefig(f)
        plt.close(f)
        f = page(
            "Load and position sensitivity",
            "Four-axis pickup   •   155 reference poses   •   10 N applied 25–50 mm ahead of the flange   •   Fixed-base quasi-static study",
        )
        ax = f.add_axes([0.1, 0.53, 0.31, 0.24])
        ax.barh(
            ["Reference", "CHD, centered", "CHD, CG bound"],
            [
                static["reference"]["max_loaded_root_bound_nm"],
                static["chd_centered"]["max_loaded_root_bound_nm"],
                static["chd_motor_cg_envelope_bounds"]["root_nm"],
            ],
            color=["#89979b", BLUE, "#60949e"],
        )
        ax.invert_yaxis()
        ax.set_xlabel("Loaded base moment bound (N·m)")
        ax.spines[["top", "right"]].set_visible(False)
        ax = f.add_axes([0.60, 0.53, 0.32, 0.24])
        ax.barh(
            ["Flat carrier", "Ribbed carrier"],
            [precision["flat_mm_10n"], precision["ribbed_mm_10n"]],
            color=["#89979b", GOLD],
        )
        ax.invert_yaxis()
        ax.set_xlabel("Adapter-only tool deflection (mm)")
        ax.spines[["top", "right"]].set_visible(False)
        note(
            f,
            0.07,
            0.365,
            "Loads to qualify",
            "The complete pickup model retains the original cable and guard\nallowance. Independent brakes, connectors and any additional\nmounts require a revised mass and load budget.",
        )
        note(
            f,
            0.54,
            0.365,
            "Precision to qualify",
            "Both adapters use distributed forces and moments on clamped seats.\nFriction, joint slip, motor behavior, backlash and assembly tolerances\nrequire bench measurements. The chart isolates adapter flexibility.",
        )
        f.text(
            0.07,
            0.105,
            f"Nominal modeled joint mass {geom['bare_joint_mass_estimate_kg']:.3f} kg, including the catalog drive and fastening hardware.",
            color=INK,
            fontsize=10,
        )
        pdf.savefig(f)
        plt.close(f)


if __name__ == "__main__":
    run()
