"""Construct an offline source-coordinate exposure witness and render the transfer review."""

import math
from itertools import product

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
from PIL import Image

from bead_volume import BeadCamera, SCALE, CENTER
from integration_camera import IntegrationCamera
from joint_mount_chd_detector_audit import check_sampling
from joint_mount_chd_field_transfer import FOLDER, ROOT, enrollment, read
from joint_mount_chd_layout import digest
from joint_mount_chd_tilt_bench import write_json
from ollama_decision import receipt


def exposure_witness():
    folder = ROOT / "field-transfer-liu-row-13-axes"
    history = read(folder / "result.json")
    source = BeadCamera(field="liu-row-13")
    evaluator = IntegrationCamera(field="liu-row-13")
    true_center = np.array(history["specimen_check"]["reference_xyz"])
    d = history["final_dials"]
    keys = ("stage_x", "stage_y", "focus", "light")
    home = np.array(source.spec.home)
    phase = SCALE[:2] * [d[k] for k in keys[:2]]
    near = round(d["focus"] * SCALE[2])
    rows = []
    # Only small motions about the final measured location. The reference label
    # scores the grid after evaluation; it does not choose the sampled poses.
    for align, section in product((False, True), range(near - 4, near + 5)):
        xy = np.rint(phase - 0.5) + 0.5 if align else phase
        q = [*(xy / SCALE[:2]), section / SCALE[2], 63.60]
        dials = dict(zip(keys, q, strict=True))
        error = home + np.array(q[:3]) * SCALE - true_center
        center_error = float(np.linalg.norm(error[:2]))
        rate = evaluator.image_rate(q)
        measured = source.analyze(rate)
        rows.append(
            dict(
                aligned=align,
                section=section,
                dials=dials,
                predicted_dn=float(rate.max()),
                reference_xy_error_px=center_error,
                reference_z_error_sections=abs(error[2]),
                detector_center_px=measured["bead_center_px"],
            )
        )
    witness = max(rows, key=lambda r: r["predicted_dn"])
    assert (
        witness["reference_xy_error_px"] <= 1.5
        and witness["reference_z_error_sections"] <= 1.25
    )
    captures = []
    for seed in range(128):
        frame = source.expose(witness["dials"], np.random.default_rng(seed))
        m = source.analyze(frame)
        captures.append(
            dict(
                seed=seed,
                peak_dn=m["peak_dn"],
                center_error_px=math.dist(m["bead_center_px"], [CENTER, CENTER]),
            )
        )
    result = dict(
        case=folder.name,
        source_sha256=digest(source.spec.folder / "source.json"),
        rows=rows,
        witness=witness,
        readouts=captures,
        passing=sum(
            2200 <= s["peak_dn"] <= 3100 and s["center_error_px"] <= 1.5
            for s in captures
        ),
    )
    write_json(FOLDER / "source-grid.json", result)
    return result


def corrective_page():
    folder = ROOT / "detector-sampling-liu-row-13"
    result = read(folder / "result.json")
    data = read(folder / "detector-sampling.json")
    optics = read(folder / "visual-audit.json")
    mechanics = read(folder / "bearing-audit.json")
    profile = read(folder / "sampling-profile.json")
    source = ROOT / "field-transfer-liu-row-13-axes" / "mechanics.json"
    assert profile["checkpoint"] == enrollment()["checkpoint"]
    assert profile["reference_mechanics_sha256"] == digest(source)
    assert profile["result_sha256"] == digest(folder / "result.json")
    assert profile["sampling_sha256"] == digest(folder / "detector-sampling.json")
    assert all(digest(folder / k) == h for k, h in mechanics["source_sha256"].items())
    assert (
        check_sampling(folder, result)
        and optics["passed"]
        and mechanics["inspection_passed"]
    )
    assert all(m["lease"] for m in result["arm_moves"])
    ids = set()
    for t in result["trace"]:
        reply = receipt(t["reply"])
        assert reply["result_id"] == t["result_id"] and reply["resolved_models"] == [
            optics["model"]
        ]
        ids.add(t["result_id"])
    assert len(ids) == len(result["trace"]) == mechanics["model_calls"]
    first = next(
        c["result"][0]["frame_id"]
        for c in result["calls"]
        if c["name"] == "stream_frames"
    )
    figures = [
        (first, "Initial field"),
        (data["return_frames"][-1], "At recovered focus"),
        (result["answer"]["frame_id"], "Final illuminated field"),
    ]
    proof_files = (
        "sampling-profile.json",
        "result.json",
        "detector-sampling.json",
        "mechanics.json",
        "replay.json",
        "visual-audit.json",
        "bearing-audit.json",
        "inspection.mp4",
    )
    write_json(
        FOLDER / "corrective.json",
        dict(
            case=folder.name,
            field=profile["field"],
            checkpoint=profile["checkpoint"],
            operations=optics["leased_operations"],
            frames=optics["frames"],
            moving=mechanics["moving_frames"],
            provider_calls=len(ids),
            passed=optics["passed"],
            peak_dn=optics["final_peak_dn"],
            xy_error_px=optics["final_xy_error_px"],
            z_error_sections=optics["final_z_error_sections"],
            selected_frames=[f for f, _ in figures],
            sha256={k: digest(folder / k) for k in proof_files},
        ),
    )
    fig = plt.figure(figsize=(11.7, 8.3))
    fig.text(
        0.06,
        0.93,
        "Recovering Liu row 13 with measured dial feedback",
        weight="bold",
        fontsize=20,
        color="#193e46",
    )
    fig.text(
        0.06,
        0.88,
        "Development run after the six enrolled attempts    /    Live Qwen2.5-VL 3B    /    Simulated four-knob arm",
    )
    for i, (fid, title) in enumerate(figures):
        ax = fig.add_axes([0.09 + i * 0.31, 0.54, 0.19, 0.25])
        with Image.open(folder / "frames" / (fid + ".png")) as im:
            pixels = np.asarray(im)
        ax.imshow(pixels, cmap="gray", vmin=0, vmax=2300, interpolation="nearest")
        ax.set_title(title, fontsize=12)
        ax.axis("off")
    ax = fig.add_axes([0.10, 0.17, 0.35, 0.25])
    sections = data["sections"]
    ax.plot(
        [s["section"] for s in sections],
        [s["median_peak_dn"] for s in sections],
        "o-",
        color="#225860",
    )
    ax.set(
        xticks=[s["section"] for s in sections],
        xlabel="Section relative to home",
        ylabel="Median peak (DN)",
        title="Five native focus sections before illumination",
    )
    fig.text(
        0.54,
        0.36,
        f'{optics["final_peak_dn"]:,} DN',
        fontsize=24,
        color="#193e46",
        weight="bold",
    )
    fig.text(0.54, 0.31, "Final peak against the 2,200–3,100 DN window")
    fig.text(
        0.54,
        0.24,
        f'{optics["final_xy_error_px"]:.3f} px lateral error, <0.001 section axial error',
    )
    fig.text(
        0.54,
        0.18,
        f'{optics["leased_operations"]} leased moves, {optics["frames"]} frames, {len(ids)} model calls',
    )
    fig.text(
        0.06,
        0.06,
        "All three sensor images share one intensity scale. The selected focus peak was revisited before adjusting the illumination.",
        fontsize=9,
    )
    return fig


def review():
    c = read(FOLDER / "campaign.json")
    grid = exposure_witness()
    fig = plt.figure(figsize=(11.7, 8.3))
    fig.text(
        0.06,
        0.93,
        "Transfer across three additional microscope fields",
        weight="bold",
        fontsize=20,
        color="#193e46",
    )
    fig.text(
        0.06,
        0.88,
        "Six enrolled first attempts    /    Fixed four-joint CHD arrangement    /    Actual recorded sensor images",
        fontsize=11,
    )
    for i, e in enumerate(x for x in c["episodes"] if x["confirm_axes"]):
        p = ROOT / e["name"]
        r = read(p / "result.json")
        fid = r["answer"]["frame_id"]
        ax = fig.add_axes([0.06 + i * 0.31, 0.57, 0.21, 0.20])
        with Image.open(p / "frames" / (fid + ".png")) as im:
            a = np.asarray(im)
        ax.imshow(
            a, cmap="gray", vmin=np.median(a), vmax=a.max(), interpolation="nearest"
        )
        ax.axis("off")
        ax.set_title(e["field"], fontsize=12)
        fig.text(
            0.06 + i * 0.31,
            0.52,
            f'{e["operations"]} leased moves, {e["frames"]} frames',
            fontsize=10,
        )
    ax = fig.add_axes([0.06, 0.17, 0.50, 0.275])
    ax.axis("off")
    data = []
    for e in c["episodes"]:
        label = (
            "Rejected limit"
            if e["outcome"] == "exposure_limited" and not e["passed"]
            else "Held" if not e["passed"] else "Passed"
        )
        data.append(
            [
                e["field"],
                "Axes available" if e["confirm_axes"] else "Ruler",
                label,
                e["axis_calls"],
            ]
        )
    t = ax.table(
        cellText=data,
        colLabels=["Field", "Readout", "Grade", "Axis calls"],
        colWidths=[0.27, 0.33, 0.23, 0.17],
        bbox=[0, 0, 1, 1],
        cellLoc="left",
        colLoc="left",
    )
    t.auto_set_font_size(False)
    t.set_fontsize(9)
    for (i, j), cell in t.get_celld().items():
        cell.set_edgecolor("white")
        cell.set_facecolor("#dcebed" if i == 0 else "#f0f5f5" if i % 2 else "white")
    ax = fig.add_axes([0.67, 0.20, 0.265, 0.235])
    for a, label in [(False, "Logged XY"), (True, "Pixel-aligned XY")]:
        rs = [r for r in grid["rows"] if r["aligned"] == a]
        ax.plot(
            [r["section"] for r in rs],
            [r["predicted_dn"] for r in rs],
            marker=".",
            label=label,
        )
    ax.axhline(2200, ls="--", color="#bc603d")
    ax.set(
        xlabel="Section relative to home",
        ylabel="Peak counts",
        title="Liu 13 at 63.60° light",
    )
    ax.legend(fontsize=7)
    fig.text(
        0.06,
        0.09,
        "Images show the final observation in each secondary-readout run, individually contrast-stretched for visibility.",
        fontsize=9,
    )
    with PdfPages(FOLDER / "field-review.pdf") as pdf:
        pdf.savefig(fig)
        correction = corrective_page()
        pdf.savefig(correction)
        plt.close(correction)
    plt.close(fig)


if __name__ == "__main__":
    review()
