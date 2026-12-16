"""Produce the comparison and floor-pad inspection sheet from checked native reactions."""

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle
from joint_mount_chd_clamp_pad_trial import DEST, Projection, FEET
from joint_mount_chd_clamp_pad_verify import attainable
from joint_mount_chd_clamp_motion import DT, read, acceptance
from joint_mount_chd_clamp_floor import ROOT
from joint_mount_chd_floor_support import shifted


def run():
    report = read(DEST / "floor-study.json")
    zone = read(DEST / "guide-zones.json")
    refusal = read(DEST / "diagonal/verified.json")["worst"]
    adjustment = read(DEST / "releveled/adjustment.json")
    rec = read(DEST / "records.json")["segments"]
    seg = next(
        s
        for s in rec
        if s["operation_index"] == 1
        and s["mode"] == "inspection"
        and s["segment_kind"] == refusal["kind"]
        and s["samples"] == refusal["samples"]
    )
    group = [
        s
        for s in rec
        if s["operation_index"] == 1
        and s["segment"] == seg["segment"]
        and s.get("trigger_tick") == refusal["trigger"]
    ]
    assert len(group) == 3
    proj = Projection(np.ones(4))
    pad = int(np.flatnonzero((FEET == refusal["pad_xy_m"]).all(1))[0])
    conditions = {}
    with np.load(DEST / "traces.npz") as archive:
        t = {k: archive[k] for k in archive}

    def curves(indices):
        return proj.demand(
            t["body"][indices],
            t["flange"][indices],
            t["axis"][indices],
            t["v"][indices],
            t["a"][indices],
        )[:, pad]

    motion = seg["offset"] + refusal["trigger"]
    for s in group:
        indexes = np.arange(s["offset"], s["offset"] + s["samples"])
        vals = curves(indexes)
        conditions[s["mode"]] = dict(
            required_n=vals.tolist(), maximum_n=float(vals.max())
        )
    tick = zone["refusal_sample"]["archive_tick"]
    end = t["flange"][tick] + ROOT + t["axis"][tick] * np.array([[0.025], [0.05]])
    w = shifted(t["body"][tick : tick + 1], ROOT)[0]
    simple = attainable(w, end, 0, pad, force=30, couple=0)
    time = np.arange(max(len(s["required_n"]) for s in conditions.values()))
    nominal = curves(motion + time)
    acceptance.save(
        DEST / "stop-witness.json",
        dict(
            stop=conditions,
            normal_required_n=nominal.tolist(),
            single_30n_force_zero_free_couple=simple,
            native_tool_to_guide_mm=zone["refusal_sample"]["native_tool_to_guide_mm"],
        ),
    )
    plt.rcParams.update(
        {
            "font.size": 10,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "figure.facecolor": "white",
        }
    )
    with PdfPages(DEST / "bench-review.pdf") as pdf:
        fig, axes = plt.subplots(1, 2, figsize=(11.7, 6.6), layout="constrained")
        fig.suptitle(
            "Bench support during four-knob microscopy", fontsize=18, fontweight="bold"
        )
        labels = [
            "Static poses",
            "Moving arm",
            "Immediate stop",
            "20 ms delay",
            "80 ms delay",
        ]
        rows = report["rows"]
        x = np.arange(5)
        ten = [
            rows[k]["no_slip"]["min_bench_kg"]
            for k in (
                "quasistatic-10N",
                "inspection-10N",
                "stop-0-10N",
                "stop-20-10N",
                "stop-80-10N",
            )
        ]
        broad = [np.nan] + [
            rows[k + "-30N"]["no_slip"]["min_bench_kg"]
            for k in ("inspection", "stop-0", "stop-20", "stop-80")
        ]
        narrow = [np.nan] + [
            zone["rows"][k]["sufficient_kg"]
            for k in ("inspection", "stop-0", "stop-20", "stop-80")
        ]
        for v, label, color, marker in [
            (broad, "30 N throughout", "#9c4928", "s"),
            (narrow, "30 N near guides, 10 N elsewhere", "#235d84", "D"),
            (ten, "10 N throughout", "#258476", "o"),
        ]:
            axes[0].plot(x, v, marker=marker, label=label, color=color)
        axes[0].set(
            xticks=x,
            xticklabels=labels,
            ylabel="Sufficient centered bench mass (kg)",
            ylim=(0, 56),
            title="900 × 700 mm pad footprint",
        )
        axes[0].tick_params(axis="x", rotation=27)
        axes[0].legend(loc="lower left", frameon=False, fontsize=9)
        ax = axes[1]
        for name, color in [
            ("stop-0", "#235d84"),
            ("stop-20", "#258476"),
            ("stop-80", "#9c4928"),
        ]:
            v = conditions[name]["required_n"]
            ax.step(
                2 * np.arange(len(v)),
                v,
                where="post",
                label=name.replace("stop-", "Stop delay ") + " ms",
                color=color,
            )
        ax.plot(2 * time, nominal, "--", label="Continued move", color="#525c63")
        ax.axhline(
            refusal["measured_lower_n"],
            color="#771c31",
            linestyle=":",
            label="Pad reading lower bound",
        )
        ax.set(
            xlabel="Time after trigger (ms)",
            ylabel="Required preload at (+450, −350) mm (N)",
            title="Focus transfer with 30 N available throughout",
        )
        ax.legend(loc="center right", frameon=True, framealpha=.94, fontsize=9)
        for ax in axes:
            ax.grid(axis="y", alpha=0.24)
        pdf.savefig(fig)
        fig.savefig(DEST / "bench-comparison.png", dpi=155)
        plt.close(fig)
        fig, ax = plt.subplots(figsize=(11.7, 8.3), layout="constrained")
        ax.set_aspect("equal")
        ax.add_patch(
            Rectangle(
                (-0.45, -0.35), 0.9, 0.7, fill=False, linestyle="--", color="#566368"
            )
        )
        d = np.array(report["combined_per_foot_demand_n"])
        for i, (x, y) in enumerate(FEET):
            ax.scatter([x], [y], s=155, c="#17595b")
            ax.annotate(
                f"({1000 * x:+.0f}, {1000 * y:+.0f}) mm\nLower preload > {d[i]:.2f} N\nReading change {adjustment['adjust_reading_by_n'][i]:+.0f} N",
                xy=(x, y),
                xytext=(8 if x < 0 else -8, -8 if y > 0 else 8),
                textcoords="offset points",
                ha="left" if x < 0 else "right",
                va="top" if y > 0 else "bottom",
            )
        ax.plot(0, 0, "+", color="#334b53", ms=14)
        ax.plot(ROOT[0], ROOT[1], "o", color="#984721")
        ax.annotate(
            "Arm root at 800 mm height",
            (ROOT[0], ROOT[1]),
            xytext=(5, 8),
            textcoords="offset points",
        )
        ax.set(
            title="Floor survey and example diagonal correction",
            xlabel="Bench X (m)",
            ylabel="Bench Y (m)",
            xlim=(-0.58, 0.58),
            ylim=(-0.49, 0.49),
        )
        fig.suptitle(
            "Read the four pads separately with the stationary bench on the scales",
            fontsize=16,
        )
        fig.text(
            0.5,
            0.01,
            "Subtract scale uncertainty per pad. Changes shown apply only to the simulated diagonal survey. Reweigh after adjustment.",
            ha="center",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    run()
