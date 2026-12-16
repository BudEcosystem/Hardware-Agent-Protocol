"""Generate the reader-fixture section and replay actual parked dial settings."""

import csv
from hashlib import sha256
from itertools import product
import json
from shutil import copyfile

import cadquery as cq
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.path import Path as PlotPath
from matplotlib.patches import PathPatch

from chd_reader_target_cad import OUT, HERE
from chd_reader_target_field import sweep


def park_sensitivity(revised):
    mission = (
        HERE
        / "generated/post-mount/chd-25/power-dress/can-grip-trial/motion-selected/park-reader/control/mission.json"
    )
    run = json.loads(mission.read_bytes())
    angles = run["observations"][-1]["dials"]
    assert (
        run["disposition"] == "verified" and run["parked_reader_check"]["within_window"]
    )
    stations = list(angles)
    actual = np.array([angles[k] for k in stations])
    grid = []
    diametral = 0.020 if revised else 0.075
    journal_radius = diametral / 2 + (10 - 2.24) * diametral / 12
    for condition in (
        "journal only",
        "journal and board reseating",
        "reseating and cube reversal",
    ):
        for sx, sy, az in product((-0.12, 0.12), (-0.12, 0.12), range(0, 360, 45)):
            direction = np.array([np.cos(np.deg2rad(az)), np.sin(np.deg2rad(az))])
            radial = direction * journal_radius
            head_xy = (
                direction * (0.015 if revised else 0.09)
                if condition != "journal only"
                else np.zeros(2)
            )
            head_lift = (
                (0.02 if revised else 0.12) if condition != "journal only" else 0
            )
            # Worst specified pocket clearance on a nominal cube, both flanks.
            play = (
                np.rad2deg(
                    np.pi / 4
                    - np.arccos(
                        (1 + (0.005 if revised else 0.015) / 3.175) / np.sqrt(2)
                    )
                )
                if condition.endswith("reversal")
                else 0
            )
            counts = []
            for sign in (-1, 1):
                apparent = []
                for plane in (0.233, 0.581):
                    gap = (
                        2.24
                        - plane
                        + (
                            (-0.025 if revised else -0.12) - head_lift
                            if sign < 0
                            else (0.025 if revised else 0.07)
                        )
                    )
                    _, err = sweep(
                        gap,
                        offset=np.array([sx, sy]) + sign * (radial + head_xy),
                        angle_deg=actual + sign * play,
                    )
                    apparent.append(actual + sign * play + err)
                counts.append(apparent)
            shift = np.array(counts[1]) - np.array(counts[0])
            for index, station in enumerate(stations):
                grid.append(
                    [
                        condition,
                        sx,
                        sy,
                        az,
                        station,
                        actual[index],
                        shift[0, index],
                        shift[1, index],
                        shift[:, index].mean(),
                    ]
                )
    prefix = "park-sensitivity" if revised else "initial-park-sensitivity"
    with (OUT / (prefix + ".csv")).open("w") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "condition",
                "fixed X offset mm",
                "fixed Y offset mm",
                "lateral shift direction deg",
                "control",
                "constant external angle deg",
                "bottom apparent change deg",
                "top apparent change deg",
                "two-die mean change deg",
            ]
        )
        w.writerows(grid)
    maxima = {
        c: max(abs(row[-1]) for row in grid if row[0] == c)
        for c in dict.fromkeys(r[0] for r in grid)
    }
    report = dict(
        input_mission_sha256=sha256(mission.read_bytes()).hexdigest(),
        parked_angles_deg=angles,
        modeled_comparisons=len(grid),
        worst_modeled_mean_shift_deg=maxima,
        note="Analog arithmetic mean for comparing the two transducers. The native firmware and its calibration are outside this replay.",
    )
    (OUT / (prefix + ".json")).write_text(json.dumps(report, indent=2) + "\n")
    return report


def section(ax, solids, limits):
    for k, s in solids.items():
        wires = (
            cq.Workplane("XZ", origin=(0, -0.001, 0))
            .newObject([s])
            .section()
            .wires()
            .vals()
        )
        paths = []
        for wire in wires:
            n = max(12, int(wire.Length() * 12))
            pts = wire.positions([i / n for i in range(n)], mode="length")
            xy = np.array([(p.x, p.z) for p in pts])
            xy = np.vstack([xy, xy[0]])
            paths.append(
                PlotPath(
                    xy,
                    [PlotPath.MOVETO]
                    + [PlotPath.LINETO] * (len(xy) - 2)
                    + [PlotPath.CLOSEPOLY],
                )
            )
        if paths:
            color = (
                "#70a6a5"
                if k in ("bridge", "base", "keeper")
                else "#cb9d6f"
                if k == "spindle"
                else "#a73e47"
                if k == "magnet"
                else "#38404a"
                if k == "U1"
                else "#43804f"
                if k == "pcb"
                else "#a1a8b0"
            )
            ax.add_patch(
                PathPatch(
                    PlotPath.make_compound_path(*paths),
                    facecolor=color,
                    edgecolor="#373d45",
                    lw=0.4,
                )
            )
    ax.set(
        xlim=limits[:2],
        ylim=limits[2:],
        aspect="equal",
        xlabel="X (mm)",
        ylabel="Z (mm)",
    )
    ax.grid(alpha=0.15)


def drawing(summary, initial):
    solids = {
        label.rsplit("/", 1)[-1]: s.moved(loc)
        for s, label, loc, _ in cq.Assembly.load(str(OUT / "small-dial-assembly.step"))
    }
    with PdfPages(OUT / "fixture-drawing.pdf") as pdf:
        fig, axes = plt.subplots(
            1, 2, figsize=(11.7, 7), gridspec_kw=dict(width_ratios=[1.15, 1])
        )
        fig.suptitle("Dial reader fixture  |  Assembly and target section", fontsize=19)
        section(axes[0], solids, (-30, 30, -8, 49))
        section(axes[1], solids, (-5.5, 5.5, -1.5, 10))
        axes[0].set_title("16 mm control knob inside its drive cup")
        axes[1].set_title("Magnet, cover and sensor on the spindle axis")
        axes[1].annotate(
            "3.175 mm N42 cube",
            (0, 3.7),
            (0, 6.9),
            ha="center",
            arrowprops=dict(arrowstyle="->"),
        )
        axes[1].annotate(
            "Hall package",
            (0, 0.55),
            (-2.7, -1.0),
            ha="center",
            arrowprops=dict(arrowstyle="->"),
        )
        fig.text(
            0.075,
            0.095,
            "Brown indicates the one-piece dial and journal. The red cube turns with the dial. Dimensions in millimetres.",
            fontsize=10,
        )
        fig.text(
            0.075,
            0.055,
            "Use the same base, Ø8 journal and head with either spindle. Nominal axial travel is 0.04 mm. Inspect both end stops.",
            fontsize=10,
        )
        fig.tight_layout(rect=(0.02, 0.20, 0.99, 0.92))
        pdf.savefig(fig)
        plt.close(fig)
        fig, axes = plt.subplots(1, 2, figsize=(11.7, 7))
        angle = np.arange(0, 360, 0.25)
        for label, z in (("Bottom die", 0.233), ("Top die", 0.581)):
            amp, error = sweep(2.24 - z)
            axes[0].plot(angle, amp, label=label)
        axes[0].set(
            xlabel="External dial angle (degrees)",
            ylabel="Differential field amplitude (mT)",
            title="Centered nominal cube and head",
            ylim=(25, 80),
        )
        axes[0].legend()
        rows = summary["worst_modeled_mean_shift_deg"]
        y = np.arange(3)
        axes[1].barh(
            y - 0.17,
            list(initial["worst_modeled_mean_shift_deg"].values()),
            height=0.32,
            color="#a7a8ac",
            label="Initial fit",
        )
        axes[1].barh(
            y + 0.17,
            list(rows.values()),
            height=0.32,
            color="#336c72",
            label="Revised fit",
        )
        axes[1].set_yticks(
            range(3), ["Journal float", "Add head reseating", "Add cube reversal"]
        )
        axes[1].axvline(
            0.6, color="#a23a36", linestyle="--", label="0.6° mission window"
        )
        axes[1].legend()
        axes[1].set(
            xlabel="Largest apparent angle change (degrees)",
            title="Same external dial angle before and after park",
        )
        for ax in axes:
            ax.grid(alpha=0.2)
        fig.suptitle("Magnetic response and stationary repeatability", fontsize=19)
        fig.text(
            0.06,
            0.12,
            "Right panel uses the four parked dial angles recorded in the healthy HMS mission. Each condition adds a modeled source of movement.",
            fontsize=10,
        )
        fig.text(
            0.06,
            0.075,
            "The sensitivity sweep uses assumed mechanical excursions. Measure both dies against an independent shaft reference on the bench.",
            fontsize=10,
        )
        fig.tight_layout(rect=(0.01, 0.18, 0.99, 0.93))
        pdf.savefig(fig)
        plt.close(fig)


def full_travel():
    # Opposite mechanical stops at a fixed external angle. The reader calibration
    # zeros can have arbitrary sub-count phases, constant across both observations.
    angles = np.arange(-65, 65.01, 0.25)
    lsb = 360 / 4096
    most = {"analog_mean_deg": 0, "quantized_mean_upper_deg": 0, "single_die_deg": 0}
    witness = {}
    scenarios = 0
    for size, sx, sy, az, bx, by in product(
        (3.075, 3.175, 3.275),
        (-0.12, 0.12),
        (-0.12, 0.12),
        range(0, 360, 45),
        (-0.015, 0.015),
        (-0.015, 0.015),
    ):
        rad = np.deg2rad(az)
        shift = (0.020 / 2 + (10 - 2.24) * 0.020 / 12) * np.array(
            [np.cos(rad), np.sin(rad)]
        ) + [bx, by]
        play = np.rad2deg(np.pi / 4 - np.arccos((1 + 0.005 / size) / np.sqrt(2)))
        ends = []
        for side in (-1, 1):
            values = []
            for z in (0.233, 0.581):
                _, err = sweep(
                    2.24 - z + side * 0.025 - (0.02 if side < 0 else 0),
                    size,
                    np.array([sx, sy]) + side * shift,
                    angle_deg=angles + side * play,
                )
                values.append(err + side * play)
            ends.append(np.array(values))
        diff = ends[1] - ends[0]
        upper = np.ceil(diff / lsb).mean(axis=0) * lsb
        lower = np.floor(diff / lsb).mean(axis=0) * lsb
        for label, curve in (
            ("analog_mean_deg", abs(diff.mean(axis=0))),
            ("quantized_mean_upper_deg", np.maximum(abs(upper), abs(lower))),
            ("single_die_deg", abs(diff).max(axis=0)),
        ):
            i = int(np.argmax(curve))
            if curve[i] > most[label]:
                most[label] = float(curve[i])
                witness[label] = dict(
                    external_deg=angles[i],
                    cube_size_mm=size,
                    max_diametral_clearance_mm=0.020,
                    fixed_xy_mm=[sx, sy],
                    journal_direction_deg=az,
                    board_half_shift_xy_mm=[bx, by],
                    bottom_top_delta_deg=diff[:, i].tolist(),
                )
        scenarios += 1
    data = dict(
        scenarios=scenarios,
        external_angles=len(angles),
        angular_step_deg=0.25,
        maxima=most,
        witness=witness,
        scope="Selected paired mechanical extremes in the free-space field model. Quantized bound allows an independent fixed sub-count origin for each die.",
    )
    (OUT / "full-travel-sensitivity.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


def publish():
    full_travel()
    initial = park_sensitivity(False)
    report = park_sensitivity(True)
    assert (
        max(report["worst_modeled_mean_shift_deg"].values())
        < 0.6
        < max(initial["worst_modeled_mean_shift_deg"].values())
    )
    drawing(report, initial)
    copyfile(HERE / "chd-reader-target-fixture.md", OUT / "README.md")
    copyfile(HERE / "chd-reader-target-bom.csv", OUT / "bom.csv")
    with (OUT / "bench-record.csv").open("w") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "spindle diameter mm",
                "external setpoint deg",
                "approach",
                "axial stop",
                "measured external angle deg",
                "bottom raw",
                "top raw",
                "bottom and top status",
                "temperature C",
                "gauge and uncertainty",
                "notes and capture ID",
            ]
        )
        for values in product(
            (16, 37.10),
            (-60, -30, 0, 30, 60),
            ("increasing", "decreasing"),
            ("lower", "upper"),
        ):
            w.writerow([*values, *([""] * 7)])
    print(report["worst_modeled_mean_shift_deg"])


if __name__ == "__main__":
    publish()
