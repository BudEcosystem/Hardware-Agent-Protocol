"""Generate the signed-load and inference-interval supplement from audited run outputs."""

import csv
import hashlib
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

ROOT = Path(__file__).resolve().parent / "generated/post-mount/chd-20"
BASE = ROOT / "bearing-loads/force-direction"
OUT = BASE / "inference-interval"
LIVE = ROOT / "simulation/13000/bearing-gravity"
STIMULI = {
    "stage-drift": "1° stage displacement",
    "camera-fault": "Camera fault report",
    "control": "Undisturbed control",
    "finish-drift": "12° stage displacement",
}
COLORS = ["#1a5c6c", "#bc5b36", "#427d5b", "#6e5e85"]


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def episodes():
    result = []
    responses = set()
    archived = [
        *(
            f"vision-interval-{case}"
            for case in ("stage-drift", "camera-fault", "control")
        ),
        *(f"vision-readback-{case}" for case in STIMULI),
    ]
    for name in archived:
        folder = LIVE / name
        audit = read(folder / "interval-audit.json")
        for name, expected in audit["source_sha256"].items():
            assert digest(folder / name) == expected
        trial = read(folder / "result.json")
        ids = [r["result_id"] for r in trial["trace"]]
        assert not responses.intersection(ids) and len(ids) == len(set(ids))
        responses.update(ids)
        row = dict(
            case=folder.name,
            audit_sha256=digest(folder / "interval-audit.json"),
            **audit,
        )
        if audit["exercised"]:
            event = read(folder / "inference-interval.json")
            row["reply_ms"] = event["reply_offset_ms"]
            row["injection_ms"] = event["injection_offset_ms"]
            row["xy_error_px"] = math.hypot(
                *trial["specimen_check"]["error_voxels"][:2]
            )
            if audit["stimulus"] == "control":
                row["optics"] = read(folder / "bearing-audit.json")["optical"]
        result.append(row)
    return result


def header(fig, title, sub):
    fig.text(0.075, 0.92, title, fontsize=21, color="#153641", weight="bold")
    fig.text(0.075, 0.865, sub, fontsize=11, color="#3b5660")


def write():
    rows = episodes()
    counterfactual = read(OUT / "same-finish-replay.json")
    assert counterfactual["source_sha256"] == digest(
        LIVE / "vision-readback-control/result.json"
    )
    a, b = counterfactual["cases"]
    assert (a["outcome"], b["outcome"]) == ("done", "unresolved") and a["finish"][
        "result_id"
    ] == b["finish"]["result_id"]
    OUT.mkdir(exist_ok=True)
    with (BASE / "signed-bearing-history.csv").open() as f:
        full = list(csv.DictReader(f))
    with (BASE / "bearing-witnesses.csv").open() as f:
        extremes = list(csv.DictReader(f))
    peak = max(extremes, key=lambda r: float(r["overturning_nm"]))
    load = read(BASE / "coupled-loads.json")
    assert (
        digest(BASE / "signed-bearing-history.csv") == load["signed_history_sha256"]
        and len(full) == load["signed_history_rows"]
    )
    exercised = [r for r in rows if r["exercised"]]
    assert {r["stimulus"] for r in exercised} >= {
        "stage-drift",
        "camera-fault",
        "control",
    }
    plt.rcParams.update(
        {"axes.spines.top": False, "axes.spines.right": False, "font.size": 10}
    )
    with PdfPages(OUT / "interval-review.pdf") as pdf:
        fig = plt.figure(figsize=(11.7, 8.3))
        header(
            fig,
            "A bearing load case needs six signed components",
            "CHD-20-100  /  adverse 10 N focus load  /  stationary housing axes  /  88.05 mm bearing datum",
        )
        ax = fig.add_axes([0.1, 0.50, 0.82, 0.26])
        for axis, color in enumerate(COLORS, 1):
            selected = [
                r
                for r in full
                if r["operation"] == peak["operation"] and int(r["axis"]) == axis
            ]
            ax.plot(
                [float(r["stroke_s"]) for r in selected],
                [math.hypot(float(r["mx_nm"]), float(r["my_nm"])) for r in selected],
                color=color,
                label=f"Joint {axis}",
            )
        ax.plot(
            float(peak["stroke_s"]),
            float(peak["overturning_nm"]),
            marker="o",
            color="#16252b",
        )
        ax.legend(ncol=4, loc="upper right")
        ax.set(
            xlabel="Time from start of focus insertion (s)",
            ylabel="Overturning moment (N·m)",
        )
        fig.text(
            0.08,
            0.36,
            f'Joint {peak["axis"]} at {float(peak["stroke_s"]):.3f} s',
            fontsize=16,
            weight="bold",
        )
        for y, label, unit, keys in (
            (0.295, "Force", "N", ("fx_n", "fy_n", "fz_n")),
            (0.24, "Moment", "N·m", ("mx_nm", "my_nm", "mz_nm")),
        ):
            values = "       ".join(
                f"{axis}   {float(peak[key]):+.3f} {unit}"
                for axis, key in zip("XYZ", keys)
            )
            fig.text(0.08, y, f"{label}          {values}", fontsize=12)
        fig.text(
            0.08,
            0.145,
            f"{len(full):,} signed joint samples cover two recorded strokes. Thirty-two limiting rows retain coincident force, moment, angle and speed.",
        )
        fig.text(
            0.08,
            0.09,
            "Use the separate full-duty and stop histories for lifetime assessment. Supplier load ratings and physical bearing stiffness remain open.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = plt.figure(figsize=(11.7, 8.3))
        header(
            fig,
            "Checking the microscope after model inference",
            "Qwen2.5-VL 3B  /  HMS workcell  /  recorded Zeiss bead volume  /  externally imposed simulation disturbances",
        )
        ax = fig.add_axes([0.075, 0.44, 0.85, 0.34])
        ax.axis("off")
        data = []
        for row in exercised:
            stimulus = row["stimulus"]
            point = (
                "Final action" if stimulus == "finish-drift" else "First image reading"
            )
            data.append(
                [
                    STIMULI[stimulus],
                    point,
                    f'{row["moves_before"]} / {row["moves_after"]}',
                    row["verified_frames"],
                    row["outcome"],
                ]
            )
        table = ax.table(
            cellText=data,
            colLabels=[
                "Condition",
                "During",
                "Moves before / after",
                "Frames",
                "Inspection",
            ],
            colWidths=[0.27, 0.23, 0.22, 0.12, 0.16],
            cellLoc="left",
            colLoc="left",
            bbox=[0, 0, 1, 1],
        )
        table.auto_set_font_size(False)
        table.set_fontsize(10)
        for (r, c), cell in table.get_celld().items():
            cell.set_edgecolor("white")
            cell.set_facecolor("#dce9ec" if r == 0 else "#f0f5f6" if r % 2 else "white")
        healthy = next(r for r in exercised if r["stimulus"] == "control")
        fig.text(
            0.075,
            0.34,
            "Fresh dial readback protects the captured frame",
            fontsize=15,
            weight="bold",
        )
        fig.text(
            0.075,
            0.27,
            "Each pose check uses all four dials and the 0.05° stationary-exposure tolerance. The same reference applies until a new capture.",
        )
        fig.text(
            0.075,
            0.21,
            f'The undisturbed inspection finished within {healthy["xy_error_px"]:.3f} native pixel and {healthy["optics"]["focus_sections"]:.3f} stack section.',
        )
        fig.text(
            0.075,
            0.17,
            "The final live reply chose hold. Replaying the control's identical finish reply completed at the original pose and held after 12° drift.",
            fontsize=9,
        )
        missed = sum(not row["exercised"] for row in rows)
        fig.text(
            0.075,
            0.13,
            f"{missed} episodes ended before the planned injection. Their original camera frames, model replies and reasons are archived.",
        )
        fig.text(
            0.075,
            0.09,
            "Timing is measured on the local host while a provider request is outstanding. Physical interlock and post-read motion need separate tests.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)
    (OUT / "campaign.json").write_text(
        json.dumps(
            dict(
                episodes=rows,
                signed_load_sha256=load["signed_history_sha256"],
                same_finish_replay_sha256=digest(OUT / "same-finish-replay.json"),
                physically_validated=False,
                review_sha256=digest(OUT / "interval-review.pdf"),
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    write()
