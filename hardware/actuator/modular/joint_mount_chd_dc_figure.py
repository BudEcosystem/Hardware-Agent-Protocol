"""Draw the capacitor-voltage and signed drive-power records from the circuit solver."""

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from joint_mount_chd_dc_capture import load


def run(folder):
    fig, axes = plt.subplots(
        2,
        2,
        figsize=(10.8, 6.6),
        sharex="col",
        layout="constrained",
        gridspec_kw={"height_ratios": [1.2, 1]},
    )
    for col, (prefix, title) in enumerate(
        [("", "Microscope recovery"), ("stop-", "Simultaneous powered stop")]
    ):
        a = np.asarray(load(folder / "circuit" / (prefix + "open-capture.csv.gz")))
        b = np.asarray(load(folder / "circuit" / (prefix + "shunt-capture.csv.gz")))
        xunit = 1 if col == 0 else 1000
        voltage, power = axes[:, col]
        for wave, label, color in [
            (a, "No shunt", "#b13d42"),
            (b, "Modeled shunt", "#106d72"),
        ]:
            voltage.plot(
                wave[:, 0] * xunit, wave[:, 1], label=label, color=color, lw=1.6
            )
        voltage.axhline(
            52.1, color="#74797e", ls=":", lw=1, label="52.1 V test ceiling"
        )
        voltage.set_title(title, loc="left", fontsize=13, weight="bold")
        voltage.legend(loc="upper left", fontsize=8)
        combined = a[:, 1, None] * a[:, 3:7]
        power.plot(a[:, 0] * xunit, combined[:, 0], lw=1.0, label="J1", color="#b66d24")
        power.plot(
            a[:, 0] * xunit,
            combined[:, 1:].sum(axis=1),
            lw=1.0,
            label="J2–J4 combined",
            color="#8b77a2",
        )
        power.plot(
            a[:, 0] * xunit,
            combined.sum(axis=1),
            lw=1.6,
            label="All drives",
            color="#253445",
        )
        power.axhline(0, color="#6a7075", lw=0.7)
        power.set_xlabel("Elapsed time (s)" if col == 0 else "Elapsed time (ms)")
        power.legend(loc="best", fontsize=8)
        for ax in (voltage, power):
            ax.margins(x=0.015)
            ax.grid(axis="y", lw=0.4, alpha=0.35)
            ax.spines[["top", "right"]].set_visible(False)
    axes[0, 0].set_ylabel("Shared link voltage (V)")
    axes[1, 0].set_ylabel("Drive input power (W)\nNegative values return energy")
    fig.suptitle(
        "Four CHD drives on a non-sinking 48 V source", fontsize=17, weight="bold"
    )
    fig.savefig(folder / "dc-link-study.pdf")
    fig.savefig(folder / "dc-link-study.png", dpi=145)
    plt.close(fig)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    run(p.parse_args().folder)
