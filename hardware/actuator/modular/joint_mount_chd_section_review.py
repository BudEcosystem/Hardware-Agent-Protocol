"""Rebuild the section recovery, camera calibration worksheet and registered outcomes."""

import csv
from os.path import relpath
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

from joint_mount_chd_integrated_review import results
from joint_mount_chd_lateral_audit import enrollment
from joint_mount_chd_section_trial import INITIAL, CASES, FIXED, DEST
from joint_mount_chd_strip_audit import ROOT, digest, read, burst_for
from joint_mount_chd_tilt_bench import write_json
from stage_calibration import reduce_sheet

OUT = DEST / "section-tracking"


def stage_sheet(folder, live, event):
    with (DEST / "stage-worksheet.csv").open() as src:
        rd = csv.DictReader(src)
        cols = rd.fieldnames
        rows = []
        for row in rd:
            if row["split"] == "training":
                for i in (1, 2, 3):
                    k = f"shutter{i}"
                    row[k] = relpath(DEST / row[k], OUT)
                rows.append(row)
    for fid in (event["repeat"][-1], event["adjusted"][-1], event["restored"]):
        frames, _ = burst_for(folder, live, fid)
        pose = live["transmission"]["exposure_dials"][fid]
        row = dict(
            group=folder.name,
            split="validation",
            x_deg=pose["stage_x"],
            y_deg=pose["stage_y"],
            focus_deg=pose["focus"],
            light_deg=pose["light"],
        )
        for i, f in enumerate(frames, 1):
            row[f"shutter{i}"] = relpath(
                folder / "frames" / (f["frame_id"] + ".png"), OUT
            )
            row[f"sha{i}"] = f["sha256"]
        rows.append(row)
    path = OUT / "stage-worksheet.csv"
    with path.open("w", newline="") as dst:
        w = csv.DictWriter(dst, cols)
        w.writeheader()
        w.writerows(rows)
    cal = reduce_sheet(path)
    write_json(OUT / "translation.json", cal)
    return cal


def review():
    aborted = ROOT / "section-ac155"
    assert enrollment(aborted)[0] == INITIAL and not (aborted / "result.json").exists()
    stack = OUT / "first-controller/section-ac155.log"
    assert "TypeError: only 0-dimensional arrays" in stack.read_text()
    failed = dict(
        case=aborted.name,
        completed=False,
        stored_frames=len(list((aborted / "frames").glob("*.png"))),
        log_sha256=digest(stack),
        files={p.name: digest(p) for p in aborted.iterdir() if p.is_file()},
    )
    write_json(OUT / "interrupted.json", failed)
    runs = results(
        [n for n in CASES if n != aborted.name] + list(FIXED), OUT / "runs.json"
    )
    corrected = ROOT / "tracked-ac155"
    live = read(corrected / "result.json")
    events = read(corrected / "section-tracking.json")
    fig = plt.figure(figsize=(11.7, 8.3))
    fig.text(
        0.06,
        0.92,
        "Tracking one bead as the focus section changes",
        fontsize=20,
        weight="bold",
    )
    ax = fig.add_axes([0.08, 0.49, 0.40, 0.28])
    previous = ROOT / "reg-grid-ac155"
    old = read(previous / "result.json")
    rows = read(previous / "detector-sampling.json")["sections"]
    ax.plot(
        [r["section"] for r in rows],
        [
            np.median(
                [
                    f["bead_center_px"][1]
                    for f in burst_for(previous, old, r["frames"][-1])[0]
                ]
            )
            for r in rows
        ],
        "o-",
        color="#097d79",
    )
    ax.axhline(23.5, color=".55", linestyle="--", linewidth=0.8)
    ax.set(
        xlabel="Native focus section",
        ylabel="Bead center along image Y (pixels)",
        title="Original scan at fixed X and Y dials",
    )
    if events and "restored" in events[0]:
        e = events[0]
        cal = stage_sheet(corrected, live, e)
        for i, (role, fid) in enumerate(
            [
                ("Before", e["repeat"][-1]),
                ("Translated", e["adjusted"][-1]),
                ("Restored", e["restored"]),
            ]
        ):
            image = fig.add_axes([0.53 + i * 0.145, 0.53, 0.13, 0.19])
            with Image.open(corrected / "frames" / (fid + ".png")) as shot:
                image.imshow(shot, cmap="gray", vmin=0, vmax=450)
            image.axhline(23.5, color="#ea6c4b", linewidth=0.55)
            image.set(xticks=[], yticks=[], title=role)
        vals = cal["validation"]
        fig.text(
            0.53,
            0.47,
            "Full-frame shift and return residuals",
            fontsize=11,
            weight="bold",
        )
        fig.text(
            0.53,
            0.43,
            "  /  ".join(
                f"{v['residual_px']:.3f} px" if "residual_px" in v else "fit rejected"
                for v in vals
            ),
            fontsize=11,
        )
    table = fig.add_axes([0.06, 0.10, 0.89, 0.25])
    table.axis("off")
    table.table(
        cellText=[
            [r["case"], r["outcome"], str(r["grade"]), r["operations"], r["frames"]]
            for r in runs
        ],
        colLabels=["Run", "Model submission", "Optical pass", "Arm moves", "Frames"],
        colWidths=[0.3, 0.25, 0.17, 0.14, 0.14],
        cellLoc="left",
        colLoc="left",
        bbox=[0, 0, 1, 1],
    )
    fig.text(
        0.06,
        0.05,
        f"The first AC−155 attempt stopped on a patch arithmetic error after {failed['stored_frames']} saved frames and has no independent grade.",
        fontsize=10,
    )
    fig.savefig(OUT / "section-review.pdf")
    plt.close(fig)


if __name__ == "__main__":
    review()
