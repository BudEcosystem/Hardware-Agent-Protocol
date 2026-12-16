"""Compare paired rates only after independently replaying both field inspections."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np

from joint_mount_chd_rate_transfer import CASES, ROOT, DEST, read, write_json
from joint_mount_chd_native_rate_trial import CASES as NATIVE


def results():
    rows = {n: read(DEST / (n + "-audit.json")) for n in (*CASES, *NATIVE)}
    ids = [uid for r in rows.values() for uid in r["model_ids"]]
    assert len(set(ids)) == len(ids)
    pairs = {}
    for field in ("liu17", "fs050"):
        records = [rows[f"native-rate{rate}-{field}"] for rate in (100, 250)]
        low, high = records
        traces = [read(ROOT / r["case"] / "result.json") for r in records]
        phases = [[m["phase"] for m in t["arm_moves"]] for t in traces]
        pairs[field] = dict(
            acceptance=[r["acceptance"] for r in records],
            outcomes=[r["outcome"] for r in records],
            identical_phase_sequence=phases[0] == phases[1],
            command_frames=[r["command_frames"] for r in records],
            traffic_reduction_percent=(
                100 * (1 - low["command_frames"] / high["command_frames"])
                if high["command_frames"]
                else None
            ),
            minimum_slack_us=[r["minimum_slack_us"] for r in records],
            pre_roll_s=[r["pre_roll_s"] for r in records],
            operations=[r["arm_operations"] for r in records],
            shutters=[r["frames"] for r in records],
        )
    return dict(cases=rows, pairs=pairs, model_decisions=len(ids))


def pages(study):
    rows = study["cases"]
    with PdfPages(DEST / "rate-review.pdf") as pdf:
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.06, 0.915, "Microscope throughput at two joint update rates", fontsize=22
        )
        fig.text(
            0.06,
            0.85,
            "Four-axis CHD-20-100   |   500 kbit/s simulated link   |   Recorded Zeiss and Liu volumes",
            fontsize=13,
        )
        ax = fig.add_axes([0.09, 0.42, 0.40, 0.32])
        for left, field in enumerate(("fs050", "liu17")):
            pair = study["pairs"][field]
            for d, rate in enumerate((100, 250)):
                position = left + (0.36 * d - 0.18)
                frames = pair["command_frames"][d]
                bars = ax.bar(
                    [position],
                    [frames / 1000],
                    width=0.32,
                    color=("#13727a", "#bc6a49")[d],
                    label=f"{rate} Hz" if left == 0 else None,
                )
                ax.bar_label(bars, fmt="%.0f", fontsize=10)
        ax.set_xticks([0, 1], ["Zeiss FS050", "Liu row 17"])
        ax.set_ylabel("Scheduled command frames (thousands)")
        ax.legend(loc="upper left", bbox_to_anchor=(0, 1.22), ncol=2, frameon=False)
        ax.spines[["top", "right"]].set_visible(False)
        for i, field in enumerate(("fs050", "liu17")):
            pair = study["pairs"][field]
            y = 0.715 - 0.14 * i
            fig.text(
                0.55,
                y,
                ("Zeiss FS050" if i == 0 else "Liu row 17"),
                fontsize=14,
                weight="bold",
            )
            fig.text(
                0.55,
                y - 0.045,
                "100 / 250 Hz outcomes   "
                + " / ".join(x.replace("_", " ") for x in pair["outcomes"]),
                fontsize=10,
            )
            fig.text(
                0.55,
                y - 0.085,
                "Operations   "
                + " / ".join(map(str, pair["operations"]))
                + "      Shutters   "
                + " / ".join(map(str, pair["shutters"])),
                fontsize=10,
            )
        fig.text(
            0.07,
            0.32,
            "The two rate cohorts use the same gallery, marked sites, fixture, real model and preloaded packet timing.",
            fontsize=12,
        )
        fig.text(
            0.07,
            0.25,
            "The coarse gate held both new sites at both rates. The native-image gate checked each of three fresh parked shutters.",
            fontsize=11,
        )
        fig.text(
            0.07,
            0.19,
            "The two substituted-field work orders stopped at the parked camera before a knob move. Each used three camera shutters.",
            fontsize=11,
        )
        fig.text(
            0.07,
            0.11,
            "Reserved bus utilization is 25.6% at 100 Hz and 64.0% at 250 Hz. Feedback reserves one additional frame per command.",
            fontsize=10,
        )
        fig.text(
            0.07,
            0.066,
            "Preloading two cycles per motion segment adds 20 ms at 100 Hz and 8 ms at 250 Hz. Host and driver timing require measurement.",
            fontsize=10,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = plt.figure(figsize=(11.7, 8.3))
        data = read(DEST / "parked-challenges.json")["results"]
        labels = [
            "integer shift",
            "fractional shift",
            "off-grid shift",
            "damaged quadrant",
            "wrong requested field",
            "unenrolled field",
            "outside translation",
            "missing signal",
        ]
        ax = fig.add_axes([0.23, 0.26, 0.69, 0.49])
        for i, (key, title, color) in enumerate(
            (
                ("coarse_released", "Coarse patches", "#bc6a49"),
                ("native_released", "Native pixels", "#13727a"),
                ("subpixel_released", "Detector phase", "#374663"),
            )
        ):
            xs = [100 * data[n][key] / data[n]["attempts"] for n in labels]
            ax.barh(
                np.arange(len(labels)) + (i - 1) * 0.23,
                xs,
                height=0.22,
                label=title,
                color=color,
            )
        ax.set_yticks(
            np.arange(len(labels)), [f"{n}  ({data[n]['attempts']})" for n in labels]
        )
        ax.invert_yaxis()
        ax.set_xlabel("Three-shutter sets authorized (%)")
        ax.set_xlim(0, 105)
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1), ncol=3, frameon=False)
        ax.spines[["top", "right"]].set_visible(False)
        fig.text(0.06, 0.915, "Field identity under detector displacement", fontsize=23)
        fig.text(
            0.06,
            0.845,
            "Offline source-volume challenge across eight enrolled optical fields and four additional unregistered fields",
            fontsize=13,
        )
        fig.text(
            0.06,
            0.14,
            "The first three groups should release. The other five should hold. Each result uses three freshly generated shutters.",
            fontsize=11,
        )
        fig.text(
            0.06,
            0.09,
            "Detector-phase matching assumes the simulated bilinear sensor response and an independently calibrated home reference.",
            fontsize=11,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    study = results()
    write_json(DEST / "comparison.json", study)
    pages(study)
