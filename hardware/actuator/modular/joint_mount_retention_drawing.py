"""Dimension the restrained output coupon and transfer its torque/angle budgets to the bench."""

import json
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle, Circle

ROOT = Path(__file__).parent / "generated/post-mount/dynamic-loads/power/brake-faults"
C = ROOT / "coupon"


def read(name):
    return json.loads((ROOT / name).read_text())


def draw():
    ori = read("orientation.json")
    sweep = read("play.json")
    static = max(
        max(v["by_tilt_deg"]["0"]["per_axis_nm"])
        for n, v in ori.items()
        if n != "six-axis"
    )
    goal = 2 * static
    angle = sweep["joints"]["J1"]["tightest"]["last_passing_deg"]
    radius = 59.5
    # Using the pad's smallest contact radius bounds the required normal force.
    target = dict(
        level_all_trajectory_static_nm=static,
        screening_torque_nm=goal,
        trial_mu=0.22,
        normal_n_per_face_at_min_radius=goal / (4 * 0.22 * 0.054),
        nominal_pad_area_mm2=154,
        angle_deg=angle,
        tangential_displacement_um=1000 * radius * np.radians(angle),
        suggested_readout_um=1.0,
        minimum_stiffness_if_zero_play_nm_rad=static / np.radians(angle),
        maximum_guide_reversal_um=7.0,
        guide_angle_deg=np.degrees(0.007 / radius),
    )
    (C / "bench-targets.json").write_text(json.dumps(target, indent=2) + "\n")
    colors = dict(
        joint="#70828c",
        rotor="#ba632e",
        frame="#496668",
        shoe="#87a5b2",
        facing="#32473c",
    )

    def rect(ax, x, y, w, h, c):
        ax.add_patch(
            Rectangle(
                (x, y), w, h, facecolor=colors[c], edgecolor="black", linewidth=0.65
            )
        )

    with PdfPages(C / "output-clamp.pdf") as pdf:
        fig, ax = plt.subplots(figsize=(9, 7))
        for r, col in [
            (76, "#c5ced2"),
            (66, colors["rotor"]),
            (48, colors["joint"]),
            (9, "white"),
        ]:
            ax.add_patch(Circle((0, 0), r, facecolor=col, edgecolor="black", lw=0.8))
        for a in (15, 195):
            for x, y, w, h, col in [
                (65, -17, 9, 34, "frame"),
                (53.5, -7.5, 20.5, 15, "frame"),
            ]:
                patch = Rectangle((x, y), w, h, fc=colors[col], ec="black")
                patch.set_transform(
                    plt.matplotlib.transforms.Affine2D().rotate_deg(a) + ax.transData
                )
                ax.add_patch(patch)
            for x, y, r in [
                (67.8, -13.2, 2.25),
                (67.8, 13.2, 2.25),
                (71.5, -9.8, 1.6),
                (71.5, 9.8, 1.6),
                (59.5, 0, 2.5),
            ]:
                v = np.array([x + 1j * y]) * np.exp(1j * np.radians(a))
                ax.add_patch(
                    Circle((v.real[0], v.imag[0]), r, fc="white", ec="black", lw=0.6)
                )
        ax.set(
            xlim=(-82, 82),
            ylim=(-82, 82),
            xlabel="Joint X (mm)",
            ylabel="Joint Y (mm)",
            aspect="equal",
        )
        ax.set_title("Output clamp • end view", loc="left", fontweight="bold")
        fig.text(
            0.08,
            0.025,
            "Rotor Ø132 × 3 integral with replacement adapter. Yokes clock at 15° and 195°.\n"
            "Use local radial / tangential coordinates on each yoke. Four M4 foot taps at (67.8, ±13.2) mm per opposing pair of yokes.\n"
            "Two matched taper pins per yoke at (71.5, ±9.8) mm. Pressure axis at (59.5, 0) mm.",
            fontsize=9,
        )
        fig.subplots_adjust(bottom=0.19)
        pdf.savefig(fig)
        plt.close(fig)
        fig, ax = plt.subplots(figsize=(10, 7))
        for x, z, w, h, c in [
            (54.04, 107, 21.96, 10, "joint"),
            (47, 152, 19, 3, "rotor"),
            (42, 150, 6, 10, "rotor"),
            (65, 117, 9, 6, "frame"),
            (68, 123, 6, 42.75, "frame"),
            (53.5, 141.25, 20.5, 6, "frame"),
            (53.5, 159.75, 20.5, 6, "frame"),
            (54, 148.85, 11, 2, "shoe"),
            (54, 150.85, 11, 1, "facing"),
            (54, 155.15, 11, 1, "facing"),
            (54, 156.15, 11, 2, "shoe"),
            (57.05, 138.85, 4.9, 10, "joint"),
            (54.5, 132.85, 10, 6, "joint"),
            (57.05, 158.15, 4.9, 10, "joint"),
            (54.5, 168.15, 10, 6, "joint"),
        ]:
            rect(ax, x, z, w, h, c)
        ax.axhline(160, lw=0.8, ls=":", color="black")
        ax.text(76, 160, "Z160 mating datum", va="bottom", fontsize=9)
        ax.annotate(
            "0.15 mm open at each face",
            xy=(64, 151.9),
            xytext=(77, 148),
            arrowprops={"arrowstyle": "->"},
            fontsize=9,
        )
        ax.annotate(
            "Two Ø2 guides per shoe\nat tangential ±4.9 mm",
            xy=(59.5, 157),
            xytext=(76, 165),
            arrowprops={"arrowstyle": "->"},
            fontsize=9,
        )
        ax.annotate(
            "6 mm yoke bridges\nM6 × 1 pressure taps",
            xy=(66, 145),
            xytext=(76, 137),
            arrowprops={"arrowstyle": "->"},
            fontsize=9,
        )
        ax.set(
            xlim=(40, 101),
            ylim=(104, 178),
            aspect="equal",
            xlabel="Local radial coordinate (mm)",
            ylabel="Joint input datum Z (mm)",
        )
        ax.set_title(
            "One yoke • radial section at tangential zero",
            loc="left",
            fontweight="bold",
        )
        fig.text(
            0.07,
            0.025,
            "Guide diameters 1.998–2.000 mm, matched bores 2.003–2.005 mm. Check free travel at test temperature.\n"
            "Face material is a replaceable 11 × 14 × 1 mm lining sample on a 2 mm steel shoe. Inspect bonded joints before loading.\n"
            "The upper adjuster reaches Z174.15. Keep the downstream region outside Ø96 clear on the restrained test fixture.",
            fontsize=9,
        )
        fig.subplots_adjust(bottom=0.19)
        pdf.savefig(fig)
        plt.close(fig)
        fig, ax = plt.subplots(figsize=(9, 5.6))
        for name, label in (
            ("first-bead", "Four-axis • 86,896 sampled poses"),
            ("six-axis", "Six-axis • home and approach"),
        ):
            d = ori[name]
            x = [int(k) for k in d["by_tilt_deg"]]
            ax.plot(
                x,
                [max(v["per_axis_nm"]) for v in d["by_tilt_deg"].values()],
                marker="o",
                label=label,
            )
        ax.axhline(
            14, ls="--", color="black", label="14 N·m installed static design limit"
        )
        ax.set(
            xlabel="Maximum tilt from installation gravity, any azimuth (°)",
            ylabel="Maximum static joint demand (N·m)",
        )
        ax.set_title(
            "Static demand changes with mounting orientation",
            loc="left",
            fontweight="bold",
        )
        ax.legend(frameon=False)
        ax.grid(alpha=0.25)
        fig.text(
            0.1,
            0.028,
            "Points maximize gravity and a 10 N tool-force ball for each sampled joint pose. Lines connect evaluated tilt angles.\n"
            "The complete digital dataset includes five pickup episodes. Bench tests still require measured gravity, load and runout.",
            fontsize=9,
        )
        fig.subplots_adjust(bottom=0.22)
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    draw()
