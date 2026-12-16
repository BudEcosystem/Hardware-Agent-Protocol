"""Assemble shutter, stage and detector-response evidence for the displaced workcell."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from PIL import Image
import numpy as np
from joint_mount_chd_fractional_trial import CASES, OUT, ROOT, read, digest, write_json
from joint_mount_chd_fractional_grid import CASES as INDEXED


def render():
    rows = [read(OUT / (n + "-audit.json")) for n in (*CASES, *INDEXED)]
    ids = [i for r in rows for i in r["decisions"]]
    assert len(set(ids)) == len(ids)
    study = read(OUT / "empirical-dither.json")
    totals = dict(
        total_commands=sum(r["command_frames"] for r in rows),
        model_responses=len(ids),
        shutters=sum(r["shutter"]["shutters"] for r in rows),
        arm_operations=sum(r["gate"]["arm_operations"] for r in rows),
        optical_response=dict(
            matched=sum(r["expected"] for r in study["summary"]),
            dither_accepted=sum(r["released"] for r in study["summary"]),
            dither_within_tolerance=sum(r["within_005_px"] for r in study["summary"]),
            single_accepted=sum(r["single_correct_releases"] for r in study["summary"]),
            single_outside=sum(r["single_outside_tolerance"] for r in study["summary"]),
        ),
    )
    write_json(OUT / "summary.json", dict(cases=rows, totals=totals))
    with PdfPages(OUT / "fractional-review.pdf") as pdf:
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.055,
            0.92,
            "A fractional detector displacement through the microscope arm",
            fontsize=19,
        )
        fig.text(
            0.055,
            0.85,
            "Source-volume installation offset throughout every shutter  |  Four rotary joints  |  100 Hz buffered commands",
            fontsize=12,
        )
        titles = [
            "Bright / integer comparison",
            "Bright / first phase run",
            "Dim / first phase run",
            "Substituted specimen",
            "Displacement beyond range",
            "Bright / indexed grid",
            "Dim / indexed grid",
        ]
        for i, (title, r) in enumerate(zip(titles, rows, strict=True)):
            y = 0.765 - 0.092 * i
            gate = read(ROOT / r["name"] / "parked-gate.json")
            with Image.open(
                ROOT / r["name"] / "frames" / (gate["frames"][-1] + ".png")
            ) as img:
                a = np.asarray(img, dtype=float)
            ax = fig.add_axes([0.055, y - 0.03, 0.048, 0.063])
            ax.imshow(
                a, cmap="gray", vmin=np.percentile(a, 5), vmax=np.percentile(a, 99.7)
            )
            ax.axis("off")
            fig.text(0.12, y + 0.005, title, fontsize=12, weight="bold")
            outcome = r["outcome"].replace("_", " ")
            detail = (
                (r["reason"] or outcome)
                if r["gate"]["released"]
                else "Held before motion"
            )
            fig.text(0.12, y - 0.024, detail[:67], fontsize=9)
            shift = r["estimate_px"]
            coordinates = (
                "integer gate"
                if shift is None
                else f"({shift[0]:+.3f}, {shift[1]:+.3f}) px"
            )
            fig.text(0.63, y + 0.006, coordinates, fontsize=11)
            fig.text(
                0.63,
                y - 0.024,
                f'{r["gate"]["arm_operations"]} arm operations   /   {r["shutter"]["shutters"]} shutters',
                fontsize=10,
            )
        fig.text(
            0.055,
            0.071,
            "Parked crops use individual display scaling. Each moving image was rechecked at the simulated load-side wrist sample.",
            fontsize=10,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.055,
            0.92,
            "Screening a detector before accepting a 0.05-pixel tolerance",
            fontsize=20,
        )
        fig.text(
            0.055,
            0.85,
            "The held-out translations use analytic Gaussian spots integrated over the full square pixel area.",
            fontsize=13,
        )
        ax = fig.add_axes([0.09, 0.41, 0.83, 0.32])
        x = np.arange(8)
        for off, k, title, c in (
            (-0.16, "single_correct_releases", "One calibrated position", "#bf714b"),
            (0.16, "within_005_px", "16 calibrated positions", "#177981"),
        ):
            values = [
                r[k]
                - (
                    r["single_outside_tolerance"]
                    if k == "single_correct_releases"
                    else 0
                )
                for r in study["summary"]
            ]
            ax.bar(x + off, values, 0.30, color=c, label=title)
        ax.set_xticks(
            x,
            [
                f'{r["sigma_px"]} px\n'
                + ("read" if r["electrons_per_dn"] is None else "shot + read")
                for r in study["summary"]
            ],
            fontsize=9,
        )
        ax.set_ylabel("Accepted within tolerance / 12")
        ax.set_ylim(0, 13)
        ax.set_yticks([0, 3, 6, 9, 12])
        ax.legend(frameon=False, ncol=2, loc="lower left", bbox_to_anchor=(0, 1.0))
        ax.spines[["top", "right"]].set_visible(False)
        fig.text(
            0.07,
            0.27,
            "Both algorithms received the same blinded test shutters. Each field used 3 calibration frames at each enrolled position.",
            fontsize=11,
        )
        fig.text(
            0.07,
            0.19,
            "The laboratory worksheet compares a three-shutter estimate with independent signed displacement measurements.",
            fontsize=11,
        )
        fig.text(
            0.07,
            0.12,
            "For the proposed 5.3 µm camera pixels, 0.05 pixel corresponds to 0.265 µm in the image plane. Include reference uncertainty.",
            fontsize=10,
        )
        fig.text(
            0.07,
            0.07,
            "The detector noise, shot conversion, optics and reference gauges in this study are simulated.",
            fontsize=10,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    render()
