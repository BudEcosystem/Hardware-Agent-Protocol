"""Generate two inspection sheets from native camera head geometry."""

import cadquery as cq
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Circle, Rectangle

from camera_head_cad import DEST, FEET, MOUNTS, PORT, SENSOR, new_parts
from camera_wrist_drawing import section


def main():
    parts = new_parts()
    with PdfPages(DEST / "installation.pdf") as pages:
        fig, axes = plt.subplots(
            1, 2, figsize=(11.7, 8.3), gridspec_kw={"width_ratios": [1.5, 1]}
        )
        fig.subplots_adjust(top=0.84, bottom=0.16, wspace=0.3)
        fig.suptitle("TA90-A   /   Ace camera head", fontsize=20, y=0.95)
        ax = axes[0]
        head = cq.importers.importStep(str(DEST / "camera-head.step")).val()
        plane = cq.Face.makePlane(360, 360, (0, 0, 85), (1, 0, 0))
        section(ax, head, plane, (1, 2), "#63747c")
        for name, color in (
            ("bracket", "#b96b20"),
            ("camera-envelope", "#236778"),
            ("field-plug-envelope", "#733756"),
            ("tail", "#216782"),
        ):
            section(ax, parts[name][0], plane, (1, 2), color)
        for z, label in (
            (0, "Joint flange"),
            (128, "Camera rear"),
            (SENSOR, "Sensor"),
            (182, "C-mount land"),
        ):
            ax.plot((15, 36), (z, z), color="#a0a0a0", lw=0.7)
            ax.text(38, z, label, va="center", fontsize=8)
        ax.set(
            xlabel="Y (mm)",
            ylabel="Z (mm)",
            title="Head section at X = 0",
            xlim=(-55, 80),
        )
        ax = axes[1]
        ax.add_patch(Rectangle((-14.5, -14.5), 29, 29, fill=False))
        ax.add_patch(Circle((7.9, -6.2), 6.5, color="#b5c9d0"))
        ax.add_patch(
            Rectangle(
                (PORT[0] - 7, PORT[1] - 6.5), 14, 20, fill=False, ec="#733756", lw=2
            )
        )
        ax.plot(*PORT, marker="+", color="#733756")
        ax.plot(7.9, -6.2, marker="+", color="#236778")
        ax.annotate(
            "Field plug envelope",
            xy=(-7, 9),
            xytext=(-18, 25),
            arrowprops={"arrowstyle": "->"},
            fontsize=8,
        )
        ax.annotate(
            "Spare I/O keepout",
            xy=(8, -7),
            xytext=(-12, -20),
            arrowprops={"arrowstyle": "->"},
            fontsize=8,
        )
        ax.set(
            xlim=(-23, 23),
            ylim=(-24, 29),
            aspect="equal",
            xlabel="Tool X (mm)",
            ylabel="Tool Y (mm)",
            title="Rear connector projection",
        )
        for ax in axes:
            ax.grid(alpha=0.13)
        fig.text(
            0.08,
            0.07,
            "R45 cable offset in two tangent arcs. Plug envelope and spare I/O keepout require inspection of the mated sample.",
            fontsize=10,
        )
        pages.savefig(fig)
        plt.close(fig)
        fig, axes = plt.subplots(
            1, 2, figsize=(11.7, 8.3), gridspec_kw={"width_ratios": [1, 1.3]}
        )
        fig.subplots_adjust(top=0.84, bottom=0.22, wspace=0.27)
        fig.suptitle("Camera support   /   machining datums", fontsize=20, y=0.95)
        bracket = cq.importers.importStep(str(DEST / "bracket.step")).val()
        ax = axes[0]
        section(
            ax,
            bracket,
            cq.Face.makePlane(200, 200, (0, 0, 13), (0, 0, 1)),
            (0, 1),
            "#344f58",
        )
        for x, y in FEET:
            ax.plot(x, y, "+", color="#b96b20")
        ax.set(title="Foot at Z = 13", xlabel="X (mm)", ylabel="Y (mm)")
        ax = axes[1]
        section(
            ax,
            bracket,
            cq.Face.makePlane(340, 340, (0, -17, 85), (0, 1, 0)),
            (2, 0),
            "#344f58",
        )
        for x, z in MOUNTS:
            ax.plot(z, x, "+", color="#b96b20")
        ax.set(title="Camera land section at Y = −17", xlabel="Z (mm)", ylabel="X (mm)")
        for ax in axes:
            ax.grid(alpha=0.15)
        fig.text(
            0.07,
            0.22,
            "Three Ø4.4 through holes at (X, Y) = (−27, 0), (+27, 0), (0, −27). Foot Z = 10 to 16.",
            fontsize=10,
        )
        fig.text(
            0.07,
            0.17,
            "Three Ø3.3 through holes at (X, Z) = (−10, 167), (+10, 167), (0, 143.3). Camera seat Y = −14.5.",
            fontsize=10,
        )
        fig.text(
            0.07,
            0.12,
            "Rail thickness 5.5. Central window Ø14 with end centers at Z = 37 and 111. Foot and ribs are integral 6061-T6.",
            fontsize=10,
        )
        fig.text(
            0.07,
            0.07,
            "All dimensions in mm. Datums reference the terminal flange axis. Confirm production corner relief and finish on first article.",
            fontsize=9,
        )
        pages.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    main()
