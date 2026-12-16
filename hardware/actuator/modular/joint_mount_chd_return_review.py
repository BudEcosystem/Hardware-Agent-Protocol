"""Render independently replayed shutter, stage and endpoint evidence."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np

from joint_mount_chd_return_transmission import report
from joint_mount_chd_return_evidence import summarize
from joint_mount_chd_return_trial import DEST
from joint_mount_chd_strip_audit import read


def review():
    rows = summarize()
    drive = report([r["case"] for r in rows])
    windows = read(DEST / "return-window.json")
    with PdfPages(DEST / "directional-return-review.pdf") as pdf:
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.06,
            0.91,
            "The same focus command can land on a different plane",
            size=19,
            weight="bold",
        )
        fig.text(
            0.06,
            0.85,
            "Predicted source-stack response and measured return at each task mark. The dashed line is the 94% optical return requirement.",
            size=11,
        )
        for j, w in enumerate(windows):
            ax = fig.add_axes([0.085 + j * 0.47, 0.40, 0.375, 0.34])
            ax.plot(
                w["bias_deg"],
                np.array(w["normalized_center_signal"]) * 100,
                color="#197579",
                lw=2,
            )
            ax.axhline(94, ls="--", color="#565a60")
            ax.axvline(0, color="#8a9598", lw=0.8)
            delta = w["direct_return_deg"] - w["survey_deg"]
            ax.scatter(
                [delta],
                [100 * w["original_dn"][-1] / max(w["original_dn"][:7])],
                label="Original missed return",
                color="#d35d37",
            )
            ax.set(
                title=w["case"].split("-")[-1].upper(),
                xlabel="Actual focus offset from best survey plane (degrees)",
                ylabel="Recovered signal (%)",
            )
            ax.legend(frameon=False, fontsize=9)
        fig.text(
            0.06,
            0.27,
            "LLS7 lost the required signal beyond +1.48° at its mark. AC−155 reached its last passing sample at +1.00°.",
            size=12,
        )
        fig.text(
            0.06,
            0.21,
            "The reference model reproduces all original survey and direct-return shutter medians within 0.8 DN on both fields.",
            size=11,
        )
        fig.text(
            0.06,
            0.15,
            "The tolerances depend on the mark and specimen. The simulated dial advances 0.16 source sections per degree.",
            size=11,
        )
        fig.text(
            0.06,
            0.09,
            "Physical bench worksheet supplied for an independent knob angle measurement and three native shutters per position.",
            size=11,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.055,
            0.92,
            "What the microscope submitted and what the source confirmed",
            size=18,
            weight="bold",
        )
        fig.text(
            0.055,
            0.86,
            "Four directional returns, two fitted-angle trials and two further fields using the frozen fitted-angle controller.",
            size=11,
        )
        ax = fig.add_axes([0.045, 0.43, 0.91, 0.33])
        ax.axis("off")
        body = []
        for r in rows:
            body.append(
                [
                    r["case"],
                    r["outcome"].replace("_", " "),
                    "Pass" if r["passed"] else "Fail",
                    f"{r['xy_px']:.2f}",
                    f"{r['z_sections']:.3f}",
                    "—"
                    if r["final_angle_error_deg"] is None
                    else f"{r['final_angle_error_deg']:.4f}",
                    str(r["frames"]),
                ]
            )
        t = ax.table(
            cellText=body,
            colLabels=[
                "Trial",
                "Submission",
                "Grade",
                "XY (px)",
                "Z (sections)",
                "Fit error (°)",
                "Frames",
            ],
            colWidths=[0.20, 0.16, 0.10, 0.12, 0.15, 0.16, 0.11],
            cellLoc="left",
            colLoc="left",
            bbox=[0, 0, 1, 1],
        )
        t.auto_set_font_size(False)
        t.set_fontsize(10)
        notes = [
            "Source limits used for both cohorts: 1.5 pixels radial and 1.25 sections axial. A stopped case shows its last position.",
            "The first LLS7 model submitted done after the coarse recovery. Its 1.364-section axial error failed independent grading.",
            "The fine-position version verifies downstream angle to 0.1° and retains the brightness threshold at the returned plane.",
            f"{sum(x['model_calls'] for x in rows)} real Qwen2.5-VL calls, {sum(x['operations'] for x in rows)} leased operations and {sum(x['frames'] for x in rows)} frames replayed against recorded specimen data.",
            "On transfer, FS−075 held because its measured centroid missed the winning X strip. AC−180 exceeded the source XY limit.",
            "These runs model the microscope, arm and shutter transport. Physical repeatability and industrial release remain open.",
        ]
        for i, line in enumerate(notes):
            fig.text(0.055, 0.36 - i * 0.052, line, size=10)
        pdf.savefig(fig)
        plt.close(fig)

        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(0.06, 0.91, "Where the lost angle occurs", size=20, weight="bold")
        fig.text(
            0.06,
            0.85,
            "The routed shaft, terminal cross-pin and microscope dial have separate terms in the fitted transmission model.",
            size=11,
        )
        ax = fig.add_axes([0.06, 0.50, 0.88, 0.25])
        ax.axis("off")
        axes = drive["episodes"][0]["axes"]
        terms = [
            [
                key,
                f"{v['shaft_half_play_deg']:.3f}",
                f"{v['pin_half_play_deg']:.3f}",
                f"{v['windup_deg']:.3f}",
                f"{v['settled_lag_deg']:.3f}",
                f"{v['stiffness_nm_rad']:.4f}",
            ]
            for key, v in axes.items()
        ]
        tab = ax.table(
            cellText=terms,
            colLabels=[
                "Knob",
                "Shaft play (°)",
                "Pin play (°)",
                "Elastic twist (°)",
                "Total lag (°)",
                "Stiffness (N·m/rad)",
            ],
            colWidths=[0.13, 0.16, 0.15, 0.18, 0.16, 0.22],
            bbox=[0, 0, 1, 1],
            cellLoc="left",
            colLoc="left",
        )
        tab.auto_set_font_size(False)
        tab.set_fontsize(10)
        fig.text(
            0.06,
            0.39,
            f"{drive['full_flank_strokes']} strokes exceeded the modeled reversal deadband. Largest signed lag prediction error {drive['max_abs_lag_residual_deg']:.4f}°.",
            size=12,
        )
        fig.text(
            0.06,
            0.32,
            "Focus has a 0.802 m flexible shaft, 0.60 mN·m of modeled dial drag and a 4.6 mm terminal pin contact diameter.",
            size=11,
        )
        fig.text(
            0.06,
            0.25,
            "Even with zero clearance, limiting elastic lag to 0.1° at this drag requires at least 0.344 N·m/rad of installed stiffness.",
            size=11,
        )
        fig.text(
            0.06,
            0.18,
            "With 0.025° allocated to each clearance term, required stiffness rises to 0.688 N·m/rad and pin-slot clearance to at most 2.0 µm.",
            size=10,
        )
        fig.text(
            0.06,
            0.11,
            "These are trade studies. Measure installed shaft and knob angles independently under load to distinguish the contributions.",
            size=11,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    review()
