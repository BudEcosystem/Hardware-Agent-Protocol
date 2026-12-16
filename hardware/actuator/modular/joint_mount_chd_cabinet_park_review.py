"""Publish the measured closeout, rest-load comparison, and injected readback result."""

import json
import subprocess

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np

from joint_mount_chd_cabinet_guide import DEST


def read(p):
    return json.loads(p.read_bytes())


def run():
    cases = [
        "dim-withdraw-park",
        "dim-settled-park",
        "dim-seat-drift",
        "dim-selected-park",
    ]
    old, normal, fault, selected = [DEST / n for n in cases]
    data = {}
    seen = set()
    for tag in ["dim-field", *cases]:
        folder = DEST / tag
        r = read(folder / "verified.json")
        ids = set(r["model_result_ids"])
        assert len(ids) == r["provider_replies"] and not (ids & seen)
        seen.update(ids)
        motion = read(folder / "indexed-offset-dim/result.json")
        placed = read(folder / "installation.json")
        frames = int(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=nb_frames",
                    "-of",
                    "csv=p=0",
                    str(folder / "inspection.mp4"),
                ],
                text=True,
            )
        )
        assert frames == r["images"]
        data[tag] = dict(
            operations=r["operations"],
            replies=len(ids),
            images=frames,
            outcome=r["outcome"],
            last_phase=r["last_phase"],
            installation=placed["mount"]["built_scenes"]["compiled_workcell"],
            image_ceiling_dn=r["exposure_limit"]["source_signal_ceiling_dn"],
            max_socket_offset_mm=r["max_loaded_socket_mm"],
            stop_triggers=r["stops"]["80"]["triggers"],
            exposure_dials=motion["final_dials"],
        )
    assert len(set(v["installation"] for v in data.values())) == 1
    normal_loads, selected_loads = [
        read(p / "park-loads.json") for p in [normal, selected]
    ]
    standard = normal_loads["policies"]["withdraw and park"]
    chosen = selected_loads["policies"]["withdraw and park"]
    assert standard["endpoint"]["joints_deg"] != chosen["endpoint"]["joints_deg"]
    motors = [v["endpoint"]["rest_torque_nm"] for v in (standard, chosen)]
    rates = [sum(x * x for x in r) for r in motors]
    times = [v["travel_seconds"] for v in (standard, chosen)]
    costs = [sum(v["squared_torque_nm2_s"]["600"]) for v in (standard, chosen)]
    start_delta = np.subtract(
        normal_loads["policies"]["hold light"]["endpoint"]["joints_deg"],
        selected_loads["policies"]["hold light"]["endpoint"]["joints_deg"],
    ).tolist()
    drift = read(fault / "drift-check.json")
    fine = read(selected / "installation-replay.json")["rest_plan"]
    plan = read(selected / "rest-poses.json")
    transition_duties = {}
    for label, folder in [("conventional", normal), ("selected", selected)]:
        entries = read(folder / "drive-duty.json")["operations"][-2:]
        assert [entry["phase"] for entry in entries] == ["withdraw light", "park"]
        transition_duties[label] = np.sum(
            [v["integral_nm2_s"] for v in entries], axis=0
        ).tolist()
    evidence = dict(
        simulated_move_command_integral_nm2_s=transition_duties,
        cases=data,
        distinct_model_replies=len(seen),
        common_installed_model=True,
        start_pose_difference_deg=start_delta,
        total_squared_holding_torque_nm2=rates,
        per_axis_600s_savings_nm2_s=(
            np.array(standard["squared_torque_nm2_s"]["600"])
            - chosen["squared_torque_nm2_s"]["600"]
        ).tolist(),
        combined_squared_torque_600s_nm2_s=costs,
        relative_reduction_600s=1 - costs[1] / costs[0],
        static_rate_reduction=1 - rates[1] / rates[0],
        closeout_seconds=times,
        selected_azimuth_deg=plan["selected"]["azimuth_deg"],
        independent_fine_minimum_deg=fine["fine_best_deg"],
        drift=drift,
    )
    (selected / "comparison.json").write_text(json.dumps(evidence, indent=2) + "\n")
    plt.rcParams.update(
        {"font.size": 11, "axes.spines.right": False, "axes.spines.top": False}
    )
    with PdfPages(selected / "park-review.pdf") as pdf:
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.06, 0.93, "Parking the four-axis microscope arm", size=25, color="#123b45"
        )
        fig.text(
            0.06,
            0.87,
            "Both views use the final observed encoder pose and the native CHD-20 assembly. The camera stand is 35 mm high.",
            size=12,
        )
        for i, (p, title, txt) in enumerate(
            [
                (
                    normal,
                    "Conventional park",
                    f"Azimuth 0°     •     {times[0]:.2f} s withdrawal and park",
                ),
                (
                    selected,
                    "Selected park",
                    f"Azimuth {plan['selected']['azimuth_deg']:.2f}°     •     {times[1]:.2f} s withdrawal and park",
                ),
            ]
        ):
            x = 0.05 + i * 0.48
            ax = fig.add_axes([x, 0.25, 0.45, 0.55])
            ax.imshow(plt.imread(p / "parked-arm.png"))
            ax.axis("off")
            fig.text(x, 0.20, title, size=17, color="#123b45")
            fig.text(x, 0.15, txt)
        fig.text(
            0.05,
            0.08,
            "The exposure report stays attached to its original frame. Five observations check the seat, withdrawal and stationary park.",
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig, axes = plt.subplots(
            2, 1, figsize=(11.7, 8.3), gridspec_kw={"height_ratios": [1.2, 1]}
        )
        fig.subplots_adjust(left=0.1, right=0.94, bottom=0.16, top=0.86, hspace=0.55)
        fig.suptitle(
            "Rest-position screening in the registered installation",
            x=0.06,
            y=0.95,
            ha="left",
            size=22,
        )
        grid = plan["candidates"]
        axes[0].plot(
            [r["azimuth_deg"] for r in grid],
            [r["total_squared_nm2"] for r in grid],
            color="#105f69",
        )
        axes[0].scatter(
            [0, plan["selected"]["azimuth_deg"]],
            rates,
            c=["#a44023", "#0e706e"],
            zorder=5,
        )
        axes[0].set(
            xlabel="Retracted rest azimuth (degrees)",
            ylabel="Sum of squared holding torques\n(N²·m²)",
        )
        idx = np.arange(4)
        for i, (p, color, label) in enumerate(
            [
                (standard, "#a44023", "Conventional park"),
                (chosen, "#0e706e", "Selected park"),
            ]
        ):
            axes[1].bar(
                idx + (i - 0.5) * 0.32,
                p["endpoint"]["rest_torque_nm"],
                0.32,
                label=label,
                color=color,
            )
        axes[1].axhline(0, color="#444", lw=0.8)
        axes[1].set(
            xticks=idx,
            xticklabels=["J1", "J2", "J3", "J4"],
            ylabel="Signed holding torque (N·m)",
        )
        axes[1].legend(frameon=False, ncol=2)
        fig.text(
            0.08,
            0.07,
            f"Over ten minutes, withdrawal, travel and dwell total {costs[0]:,.0f} and {costs[1]:,.0f} N²·m²·s respectively. Calculation includes gravity and cable springs.",
        )
        fig.text(
            0.08,
            0.038,
            "The model omits controller losses, winding temperature, dynamic torque and guide preload. Characterize all four real drives.",
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.06,
            0.93,
            "An encoder discrepancy at the illumination knob",
            size=23,
            color="#123b45",
        )
        rows = [
            ["Observation", "Simulated result"],
            [
                "First J1 reading",
                f"Three counts offset ({drift['controller_difference_deg']:.5f}° difference)",
            ],
            ["Next J1 reading", "Returned to simulated plant position"],
            [
                "Apparent lateral change at 25 / 50 mm",
                " / ".join(
                    f"{v:.3f} mm" for v in drift["geometry"]["reported_lateral_mm"]
                ),
            ],
            [
                "Arm command after the mismatch",
                "None. Last completed operation was the light turn.",
            ],
            [
                "Optical result",
                f"Exposure limited, ceiling {data['dim-seat-drift']['image_ceiling_dn']:,.0f} DN, threshold 2,200 DN",
            ],
        ]
        ax = fig.add_axes([0.06, 0.38, 0.89, 0.42])
        ax.axis("off")
        tb = ax.table(
            cellText=rows[1:],
            colLabels=rows[0],
            loc="center",
            cellLoc="left",
            colLoc="left",
            colWidths=[0.44, 0.56],
        )
        tb.auto_set_font_size(False)
        tb.set_fontsize(11)
        tb.scale(1, 2.1)
        fig.text(
            0.06,
            0.25,
            "The offset was injected into a controller-side readback. The simulated mechanism stayed at its measured seat.",
            fontsize=12,
        )
        fig.text(
            0.06,
            0.18,
            "The controller requires two fresh, consistent encoder and dial observations before withdrawing. A mismatch retains the optical evidence.",
        )
        fig.text(
            0.06,
            0.10,
            "Physical validation needs independent output encoders, a measured settling interval, and load-side measurements at the socket.",
        )
        pdf.savefig(fig)
        plt.close(fig)
    return evidence


if __name__ == "__main__":
    run()
