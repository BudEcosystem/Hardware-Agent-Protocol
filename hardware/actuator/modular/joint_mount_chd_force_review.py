"""Reconcile signed force replays and camera decisions and render the design review."""

import csv
import hashlib
import math
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from PIL import Image

from joint_mount_chd_native_spot import refine
from ollama_decision import receipt

ROOT = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
D = ROOT / "bearing-loads/force-direction"
LIVE = ROOT / "simulation/13000/bearing-gravity"
RUNS = (
    ("qwen-risk-down", "Down • 60k", "Force interlock"),
    ("qwen-risk-up", "Up • 60k", "Vision hold"),
    ("qwen-stiffer-down", "Down • 100k", "Vision hold"),
    ("qwen-refined-up", "Up • 60k, pixel fit", "Completed"),
    ("qwen-refined-down", "Down • 100k, pixel fit", "Completed"),
    ("force-witness-100000", "Remount • 100k", "Force interlock"),
    ("force-witness-125000", "Remount • 125k", "Model hold"),
    ("force-witness-100000-stage", "Remount • 100k, stage prompt", "Force interlock"),
    ("force-witness-125000-stage", "Remount • 125k, stage prompt", "Completed"),
)


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect():
    hashes = {}
    ids = []

    def record(p):
        hashes[str(p.relative_to(ROOT))] = digest(p)
        return read(p)

    def inference(row):
        stamp = receipt(row["reply"])
        assert all(row[k] == v for k, v in stamp.items())
        assert stamp["resolved_models"] == ["qwen2.5vl:3b"]
        ids.append(stamp["result_id"])

    scenarios = {}
    for name in (
        "transverse-sweep",
        "bearing-screen",
        "independent-directions",
        "fit-uncertainty",
        "remounted-directions",
    ):
        data = record(D / (name + ".json"))
        assert all(
            row["capture_pass"] and "unresolved" not in row for row in data["cases"]
        )
        counts = {}
        for row in data["cases"]:
            group = str(row.get("bearing_nm_rad", 60000))
            n = counts.setdefault(group, [0, 0])
            n[0] += int(
                row["radial_and_tilt_pass"] and row["peak_guide_radial_n"] <= 20
            )
            n[1] += 1
        if "summary" in data:
            for group, (passed, total) in counts.items():
                statistics = data["summary"].get(group, data["summary"])
                assert (passed, total) == (statistics["passed"], statistics["cases"])
        scenarios[name] = counts
    coupled = record(D / "coupled-loads.json")
    for name, key in (("bearing-witnesses", "bearing"), ("mount-witnesses", "mount")):
        p = D / (name + ".csv")
        hashes[str(p.relative_to(ROOT))] = digest(p)
        assert digest(p) == coupled[key + "_witnesses_sha256"]
    history = D / "signed-bearing-history.csv"
    assert digest(history) == coupled["signed_history_sha256"]
    hashes[str(history.relative_to(ROOT))] = digest(history)
    with history.open() as f:
        samples = list(csv.DictReader(f))
    assert (
        len(samples)
        == coupled["signed_history_rows"]
        == 4 * sum(o["samples"] for o in coupled["operations"])
    )
    groups = {}
    for r in samples:
        key = (r["operation"], r["axis"])
        group = groups.setdefault(key, [])
        assert int(r["tick"]) == len(group)
        assert math.isclose(
            float(r["stroke_s"]), len(group) * coupled["sample_interval_s"]
        )
        group.append(r)
    assert len(groups) == len(coupled["operations"]) * 4
    metrics = {
        "axial": lambda r: abs(float(r["fz_n"])),
        "radial": lambda r: math.hypot(float(r["fx_n"]), float(r["fy_n"])),
        "overturning": lambda r: math.hypot(float(r["mx_nm"]), float(r["my_nm"])),
        "shaft": lambda r: abs(float(r["mz_nm"])),
    }
    with (D / "bearing-witnesses.csv").open() as f:
        extremes = list(csv.DictReader(f))
    assert {(r["operation"], r["axis"], r["limiting"]) for r in extremes} == {
        (*key, metric) for key in groups for metric in metrics
    }
    for row in extremes:
        group = groups[(row["operation"], row["axis"])]
        witness = group[int(row["tick"])]
        assert all(row[key] == val for key, val in witness.items())
        metric = metrics[row["limiting"]]
        assert math.isclose(metric(witness), max(map(metric, group)), rel_tol=1e-12)
        assert math.isclose(metrics["radial"](row), float(row["fr_n"]))
        assert math.isclose(metrics["overturning"](row), float(row["overturning_nm"]))
        assert row["shaft_nm"] == row["mz_nm"]
    runs = []
    for name, label, outcome in RUNS:
        folder = LIVE / name
        audit = record(folder / "bearing-audit.json")
        for file, checksum in audit["source_sha256"].items():
            assert digest(folder / file) == checksum
        result = read(folder / "result.json")
        for row in result["trace"]:
            inference(row)
        if outcome == "Completed":
            assert (
                audit["inspection_passed"] and audit["optical"]["centering_px"] <= 1.5
            )
        elif outcome == "Force interlock":
            assert (
                audit["max_guide_radial_n"] > 20
                and audit["observed_refusal"]["effect"] == "none"
            )
        elif outcome == "Model hold":
            assert (
                audit["leased_operations"] == 0
                and result["trace"][-1]["action"] == "hold"
            )
        else:
            assert result["trace"][-1]["visual_measurement"]["status"] == "hold"
        runs.append(
            dict(
                case=name,
                configuration=label,
                outcome=outcome,
                operations=audit["leased_operations"],
                frames=audit["frames"],
                calls=len(result["trace"]),
            )
        )
    challenge = record(D / "vision-challenge/results.json")
    for row in challenge["cases"]:
        inference(row["inference"])
        path = D / "vision-challenge" / (row["case"] + ".png")
        assert row["passed"] and row["image_digest"] == digest(path)
        assert refine(path.read_bytes(), row["inference"]["visual_measurement"]) == (
            row["result"],
            row["fit"],
        )
    for row in record(D / "prompt-comparison.json"):
        for attempt in row["trace"]:
            inference(attempt)
    assert len(set(ids)) == len(ids)
    return dict(
        scenarios=scenarios,
        total_replays=sum(
            n for groups in scenarios.values() for _, n in groups.values()
        ),
        episodes=runs,
        distinct_model_responses=len(ids),
        sha256=hashes,
        physically_validated=False,
    )


def report(data):
    plt.rcParams.update(
        {"font.size": 10, "axes.spines.top": False, "axes.spines.right": False}
    )

    def header(fig, title, sub):
        fig.text(0.07, 0.94, title, fontsize=22, weight="bold", color="#173745")
        fig.text(0.07, 0.89, sub, fontsize=11, color="#334d58")

    with PdfPages(D / "force-review.pdf") as pdf:
        fig = plt.figure(figsize=(11.7, 8.3))
        header(
            fig,
            "A changing focus load sets the bearing target",
            "CHD-20-100 candidate  /  four-axis pickup  /  modeled output-bearing stiffness",
        )
        ax = fig.add_axes([0.08, 0.46, 0.49, 0.34])
        rows = read(D / "transverse-sweep.json")["cases"]
        for mag, color in zip(
            (2.5, 5, 7.5, 10), ("#aacbd4", "#5896a4", "#246476", "#182e56")
        ):
            peak = {}
            for r in rows:
                if r["magnitude_n"] == mag:
                    deg = r["azimuth_deg"]
                    peak[deg] = max(peak.get(deg, 0), r["peak_guide_radial_n"])
            peak[360] = peak[0]
            ax.plot(
                sorted(peak),
                [peak[k] for k in sorted(peak)],
                color=color,
                label=f"{mag:g} N",
            )
        ax.axhline(20, color="#ad5438", ls="--")
        ax.set(
            xlabel="Local force angle (degrees from station tangent toward up)",
            ylabel="Peak guide reaction (N)",
            title="Transverse load at 60,000 N·m/rad",
            xticks=range(0, 361, 60),
        )
        ax.legend(ncol=4, fontsize=8, loc="lower left")
        ax = fig.add_axes([0.68, 0.46, 0.27, 0.34])
        fit = read(D / "fit-uncertainty.json")["summary"]
        values = [v["max_radial_n"] for v in fit.values()]
        ax.bar(["100,000", "125,000"], values, color=["#b65c40", "#37847e"], width=0.55)
        ax.axhline(20, color="#ad5438", ls="--")
        ax.set(
            ylim=(0, 24),
            ylabel="Maximum guide reaction (N)",
            xlabel="Bearing tilt stiffness (N·m/rad)",
            title="Remount and angular variation",
        )
        for i, v in enumerate(values):
            ax.text(i, v + 0.6, f"{v:.2f} N", ha="center")
        fig.text(
            0.08,
            0.31,
            "125,000 N·m/rad is the provisional first-article target",
            fontsize=16,
            weight="bold",
        )
        fig.text(
            0.08,
            0.255,
            "At 100,000, nominal geometry passed 512/512 independent samples. Remount variation passed 124/156.",
        )
        fig.text(
            0.08,
            0.21,
            "At 125,000, all 156 remount samples and 612 follow-up strokes passed. Peak follow-up lateral offset was 0.178 mm.",
        )
        fig.text(
            0.08,
            0.165,
            "The two signed focus insertions reached 68.20 N·m overturning at the root under the adverse mixed load.",
        )
        fig.text(
            0.08,
            0.085,
            "Assumptions include synthetic guide measurements and a 20 N guide characterization ceiling. Physical bearing data are pending.",
            fontsize=9,
        )
        pdf.savefig(fig)
        fig.savefig(D / "force-envelope.png", dpi=140)
        plt.close(fig)
        fig = plt.figure(figsize=(11.7, 8.3))
        header(
            fig,
            "The microscope trial exercised motion and refusal",
            "Live Qwen2.5-VL 3B decisions through HMS  /  recorded bead-stack pixels  /  simulated arm and instruments",
        )
        cols = [
            "liu-row-8-local-observed",
            "zeiss-lls7-local-observed",
            "zeiss-lls7-local-single-hot-pixel",
            "zeiss-lls7-local-equal-doublet",
        ]
        for i, (case, title) in enumerate(
            zip(
                cols,
                (
                    "Liu • located",
                    "Zeiss • located",
                    "Hot pixel • hold",
                    "Equal doublet • hold",
                ),
            )
        ):
            ax = fig.add_axes([0.07 + i * 0.225, 0.60, 0.19, 0.21])
            with Image.open(D / "vision-challenge" / (case + ".png")) as img:
                ax.imshow(img, cmap="gray", interpolation="nearest")
            ax.set_title(title, fontsize=11)
            ax.axis("off")
        table_ax = fig.add_axes([0.07, 0.20, 0.85, 0.35])
        table_ax.axis("off")
        tab = table_ax.table(
            cellText=[
                [
                    r["configuration"],
                    r["outcome"],
                    r["operations"],
                    r["frames"],
                    r["calls"],
                ]
                for r in data["episodes"]
            ],
            colLabels=[
                "Trial",
                "Observed outcome",
                "Leased ops",
                "Frames",
                "LLM calls",
            ],
            colWidths=[0.36, 0.23, 0.14, 0.13, 0.14],
            cellLoc="left",
            colLoc="left",
            bbox=[0, 0, 1, 1],
        )
        tab.auto_set_font_size(False)
        tab.set_fontsize(9)
        for (r, c), cell in tab.get_celld().items():
            cell.set_edgecolor("white")
            cell.set_facecolor(
                "#dce9ec" if r == 0 else ("#f1f5f6" if r % 2 else "white")
            )
        fig.text(
            0.07,
            0.14,
            "The 125k stage-prompt run centered the bead within 0.48 native pixel and focused within 0.16 stack section.",
        )
        fig.text(
            0.07,
            0.10,
            "One action reply required a schema retry. The original-prompt run at the same stiffness held before moving.",
        )
        fig.text(
            0.07,
            0.05,
            "Eight transformed specimen frames passed. Blank, hot-pixel and equal-doublet controls all held. Two independent source frames.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    campaign = collect()
    report(campaign)
    (D / "campaign.json").write_text(json.dumps(campaign, indent=2) + "\n")
