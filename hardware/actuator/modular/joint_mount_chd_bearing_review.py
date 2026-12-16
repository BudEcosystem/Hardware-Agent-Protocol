"""Generate the combined bearing-load and microscope alignment review from raw results."""

import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from reportlab.lib.colors import HexColor
from reportlab.pdfgen import canvas

DEST = Path(__file__).resolve().parent / "generated/post-mount/chd-20/bearing-loads"
CHD = DEST.parent
LIVE = CHD / "simulation/13000/bearing-gravity"


def load_plot():
    src = json.loads((CHD / "foundation/dynamic-reactions.json").read_text())["records"]
    with np.load(DEST / "bearing-history.npz") as data:
        w = data["hinge_wrench"]
        stop = np.array([r["model"] == "powered stop" for r in src])[data["case_index"]]
    f = np.linalg.norm(w[:, :, :2], axis=2)
    m = np.hypot(w[:, :, 3] + 0.08805 * w[:, :, 1], w[:, :, 4] - 0.08805 * w[:, :, 0])
    fig, axes = plt.subplots(1, 4, figsize=(15, 3.7), constrained_layout=True)
    for axis, ax in enumerate(axes):
        for s, col, name in [
            (False, "#107c83", "Working cycle"),
            (True, "#cf7333", "Powered stop"),
        ]:
            ax.scatter(
                f[stop == s, axis],
                m[stop == s, axis],
                s=1.5,
                c=col,
                alpha=0.45,
                lw=0,
                rasterized=True,
                label=name,
            )
        ax.set(
            title=f"Joint {axis+1}",
            xlabel="Radial force (N)",
            xlim=(0, None),
            ylim=(0, None),
        )
        ax.grid(alpha=0.22)
        ax.spines[["right", "top"]].set_visible(False)
    axes[0].set_ylabel("Overturning moment (N·m)")
    fig.savefig(DEST / "coupled-loads.png", dpi=150)
    plt.close(fig)


def run():
    load_plot()
    c = canvas.Canvas(str(DEST / "bearing-review.pdf"), pagesize=(840, 595))
    c.setTitle("CHD bearing duty and weight-induced alignment")

    def txt(x, y, s, sz=11, b=False, color="#153941"):
        c.setFillColor(HexColor(color))
        c.setFont("Helvetica-Bold" if b else "Helvetica", sz)
        c.drawString(x, y, s)

    def head(n, title, sub):
        txt(29, 558, "TriAct  /  CHD-20-100  /  four-axis pickup", 12, True, "#157378")
        txt(29, 523, title, 24, True)
        txt(29, 499, sub)
        c.setStrokeColor(HexColor("#92a9a6"))
        c.line(29, 483, 810, 483)
        txt(
            29,
            20,
            "DIGITAL ENGINEERING STUDY   /   0.25 kg PAYLOAD   /   PHYSICAL BEARING DATA PENDING",
            9,
            True,
        )
        txt(775, 20, n, 9, True)

    head(
        "1 / 2",
        "Combined load on each output bearing",
        "40 microscope operations and 252 alternative powered stops. Bearing center at Z88.05 mm from the primitive input face.",
    )
    c.drawImage(
        str(DEST / "coupled-loads.png"), 27, 268, 784, 192, preserveAspectRatio=True
    )
    txt(
        34,
        252,
        "Working cycle (teal)     Powered stops (orange)     Axis scales vary by joint.",
        10,
    )
    txt(
        31,
        221,
        "Simultaneous loads at peak overturning moment during the working cycle",
        15,
        True,
    )
    peaks = list(csv.DictReader((DEST / "coupled-peaks.csv").open()))
    xs = [31, 110, 240, 377, 510, 669]
    for x, t in zip(
        xs,
        [
            "Joint",
            "Motion",
            "Radial (N)",
            "Signed axial (N)",
            "Overturning (N m)",
            "Shaft-axis (N m)",
        ],
    ):
        txt(x, 196, t, 10, True, "#157378")
    for i, r in enumerate(
        r
        for r in peaks
        if float(r["center_z_mm"]) == 88.05
        and r["regime"] == "recorded motion"
        and r["limiting_quantity"] == "overturning_nm"
    ):
        values = [
            r["axis"],
            r["phase"],
            *[
                f"{float(r[k]):.2f}"
                for k in ("radial_n", "fz_n", "overturning_nm", "mz_nm")
            ],
        ]
        for x, t in zip(xs, values):
            txt(x, 172 - 21 * i, t)
    txt(
        31,
        73,
        "Ask the supplier for the bearing center, combined moment/force capacity, tilt stiffness, preload and oscillatory service life.",
        10,
    )
    txt(
        31,
        53,
        "Signed components, speeds and sample timing are available for each joint. The motor mass split and centroid are modeled.",
        10,
    )
    c.showPage()
    head(
        "2 / 2",
        "Bearing tilt changes microscope alignment",
        "The home calibration fixes one measured flange pose. Gravity redistributes across the output bearings as the pickup moves.",
    )
    txt(29, 453, "Five guide insertions with the 100 N/mm focus support", 15, True)
    xs = [29, 200, 337, 497, 666]
    for x, t in zip(
        xs,
        [
            "Bearing (N m/rad)",
            "Pass count",
            "Min entry (mm)",
            "Max seated (mm)",
            "Seating limit (mm)",
        ],
    ):
        txt(x, 429, t, 10, True, "#157378")
    sweep = json.loads((DEST / "insertion-sweep.json").read_text())["cases"]
    for i, row in enumerate(
        r
        for r in sweep
        if r["self_weight_tilt"] and r["focus_guide_stiffness_n_mm"] == 100
    ):
        seats = [
            r["max_lateral_mm"] for r in row["insertions"] if "max_lateral_mm" in r
        ]
        vals = [
            f"{row['bearing_nm_rad']:,}",
            f"{row['passing']} / 5",
            f"{min(r['inlet_margin_mm'] for r in row['insertions']):+.3f}",
            f"{max(seats):.3f}",
            "0.250",
        ]
        for x, s in zip(xs, vals):
            txt(x, 404 - 18 * i, s)
    txt(
        29,
        267,
        "Seated values include only insertions that captured the journal. Negative entry margin means the journal missed the inlet.",
        10,
    )
    txt(29, 235, "Live Claude/HMS checks on the recorded Zeiss field", 15, True)
    xs = [29, 167, 298, 423, 555, 688]
    for x, t in zip(
        xs,
        [
            "Bearing (N m/rad)",
            "Focus (N/mm)",
            "Outcome",
            "Moves / frames",
            "Min entry (mm)",
            "Max seat (mm)",
        ],
    ):
        txt(x, 212, t, 10, True, "#157378")
    for i, name in enumerate(("k30000", "k60000", "k60000-guide150", "k100000")):
        r = json.loads((LIVE / name / "bearing-audit.json").read_text())
        v = [
            f"{r['simulated_bearing_nm_rad']:,.0f}",
            str(r["focus_guide_n_mm"]),
            r["outcome"],
            f"{r['leased_operations']} / {r['frames']}",
            f"{r['min_focus_capture_margin_mm']:+.3f}",
            "n/a" if r["max_lateral_mm"] is None else f"{r['max_lateral_mm']:.3f}",
        ]
        for x, s in zip(xs, v):
            txt(x, 188 - 21 * i, s)
    txt(
        29,
        78,
        "The stiffer focus support uses the same geometry. Measure the complete mounted stiffness at the journal before accepting this case.",
        10,
    )
    txt(
        29,
        57,
        "The supplier must establish bearing capacity and stiffness separately. The recorded inspection alone cannot establish life or retention.",
        10,
    )
    c.showPage()
    c.save()


if __name__ == "__main__":
    run()
