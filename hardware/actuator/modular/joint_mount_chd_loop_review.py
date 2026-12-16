"""Produce a bench worksheet and figure from the verified cable and microscope runs."""

import csv
import numpy as np

from joint_mount_chd_harness_microscope import OUT, CASE
from joint_mount_chd_workcell_mount_verify import read


def render(out):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from PIL import Image

    data = read(out / "verification.json")
    setting = read(out / "root-setting.json")
    results = data["rate-120-adjusted"]
    fig, axes = plt.subplots(2, 2, figsize=(11, 8.1), layout="constrained")
    ax = axes[0, 0]
    pts = sorted(setting["candidates"], key=lambda row: row["neutral_deg"])
    ax.plot(
        [v["neutral_deg"] for v in pts],
        [max(v["peak_nm"].values()) for v in pts],
        color="#245166",
    )
    ax.axhline(14, color="#b54f34", ls="--", label="14 N·m holding limit")
    ax.plot(
        15,
        max(setting["selected"]["peak_nm"].values()),
        "o",
        color="#308368",
        label="Selected +15°",
    )
    ax.set(
        title="Root setting on the two training routes",
        xlabel="J1 cable neutral (°)",
        ylabel="Peak shaft demand (N·m)",
    )
    ax.legend(frameon=False, fontsize=8)
    ax = axes[0, 1]
    names = ["bright", "rate-100", "rate-120", "rate-120-adjusted"]
    peaks = [data[n]["peak_screen_nm"] for n in names]
    ax.barh([3, 2, 1, 0], peaks, color=["#62869a", "#62947f", "#bb6c59", "#308368"])
    ax.set_yticks(
        [3, 2, 1, 0],
        ["Mass only", "1.0 N·m/rad · 0°", "1.2 N·m/rad · 0°", "1.2 N·m/rad · +15°"],
    )
    for i, v in enumerate(peaks):
        ax.text(
            v - 0.18,
            3 - i,
            f"{v:.6f}" if names[i] == "rate-120" else f"{v:.3f}",
            ha="right",
            va="center",
            color="white",
            weight="bold",
        )
    ax.axvline(14, color="#843e2c", ls="--", lw=1)
    ax.set(
        title="Peak during each live microscope work order",
        xlabel="Static shaft demand (N·m)",
        xlim=(0, 15),
    )
    ax = axes[1, 0]
    live = read(out / names[-1] / CASE / "result.json")
    ordered = list(live["transmission"]["exposure_dials"])
    frame = max(ordered, key=lambda x: int(x.rsplit("-", 1)[1]))
    with Image.open(out / names[-1] / CASE / "frames" / (frame + ".png")) as im:
        ax.imshow(
            np.asarray(im), cmap="gray", interpolation="nearest", vmin=0, vmax=4095
        )
    ax.set(
        title="Final recorded-volume exposure, +15° run",
        xlabel="Detector column (pixels)",
        ylabel="Detector row (pixels)",
    )
    ax = axes[1, 1]
    rows = results["guide_comparison"]
    xpos = np.arange(len(rows))
    for dx, k, c, label in (
        (-0.19, "output_feedback", "#308368", "Output feedback"),
        (0.19, "motor_only", "#62869a", "Motor-side only"),
    ):
        values = [r[k].get("max_lateral_mm", float("nan")) for r in rows]
        ax.bar(xpos + dx, values, width=0.36, color=c, label=label)
        for x, v in zip(xpos + dx, values):
            if not np.isfinite(v):
                ax.text(x, 0.055, "unresolved", rotation=90, ha="center", fontsize=8)
    for i, row in enumerate(rows):
        revised = row["motor_only"].get("two_contact_isotropic_liner", {})
        if revised.get("radial_and_tilt_pass"):
            ax.scatter(
                [i + 0.19],
                [revised["max_lateral_mm"]],
                color="#744f8b",
                marker="D",
                label="Two-site liner comparison",
                zorder=3,
            )
    ax.axhline(0.25, color="#b54f34", ls="--", label="Lateral tolerance")
    ax.set_xticks(xpos, [r["station"].replace("stage_", "") for r in rows], rotation=25)
    ax.set(
        title="Loaded journal during replayed insertions",
        ylabel="Maximum lateral error (mm)",
    )
    ax.legend(frameon=True, facecolor="white", framealpha=1.0, edgecolor="none", fontsize=8)
    fig.savefig(out / "harness-inspection.png", dpi=160)
    fig.savefig(out / "harness-inspection.pdf")
    plt.close(fig)


def worksheet(out):
    data = read(out / "verification.json")
    mount = data["rate-120-adjusted"]
    poses = [
        ("negative transfer", [-55.0, 0, 0, 0]),
        ("home", [0.0] * 4),
        ("J1 stress-free setting", [15.0, 0, 0, 0]),
        ("previous focus refusal", data["rate-120"]["refusal"]["pose_deg"]),
        ("adjusted peak", mount["peak_pose_deg"]),
    ]
    headings = [
        "pose",
        "joint",
        "approach",
        "state",
        "repeat",
        "j1_deg",
        "j2_deg",
        "j3_deg",
        "j4_deg",
        "actual_joint_deg",
        "holding_torque_nm",
        "expanded_torque_uncertainty_nm",
        "measured_free_length_mm",
        "minimum_radius_mm",
        "jacket_temp_c",
        "build_and_clamp_id",
        "instrument_reference",
        "timestamp",
    ]
    with (out / "bench-capture.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(headings)
        for label, angles in poses:
            for joint in ("J1", "J2", "J3"):
                for approach in ("increasing", "decreasing"):
                    for state in ("tare", "dressed", "repeat-tare"):
                        w.writerow(
                            [
                                label,
                                joint,
                                approach,
                                state,
                                1,
                                *angles,
                                *[""] * (len(headings) - 9),
                            ]
                        )


if __name__ == "__main__":
    render(OUT)
    worksheet(OUT)
    from joint_mount_chd_optics_review import camera_video

    camera_video(OUT / "rate-120-adjusted" / CASE, output=OUT / "rate-120-adjusted")
