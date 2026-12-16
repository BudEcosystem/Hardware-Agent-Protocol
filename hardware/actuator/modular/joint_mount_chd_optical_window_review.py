"""Reconcile and render the selected arm's optical-window and disconnect trials."""

import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
from PIL import Image

from joint_mount_chd_layout import digest
from joint_mount_chd_optical_window import DEST, ROOT, OUT
from joint_mount_chd_tilt_bench import write_json
from ollama_decision import receipt

CASES = {
    "selected": "Zeiss, selected",
    "baseline": "Zeiss, baseline",
    "liu-8": "Liu field 8, selected",
    "liu-8-confirmed": "Liu field 8, wrist travel limit",
    "liu-8-band": "Liu field 8, reachable exposure",
    "liu-17": "Liu field 17, selected",
    "camera-fault": "Camera lost during localization",
    "survey-fault": "Camera lost during action selection",
}


def read(path):
    return json.loads(path.read_bytes())


def review():
    replay = read(DEST / "decision-replay.json")
    checkpoint = replay["checkpoint"]
    decision_ids = set()

    def verify(row):
        model = receipt(row["reply"])
        assert model["result_id"] == row["result_id"] and model["resolved_models"] == [
            replay["model"]
        ]
        assert model["result_id"] not in decision_ids
        decision_ids.add(model["result_id"])

    for row in replay["rows"]:
        assert row["source_sha256"] == digest(ROOT / row["case"] / "result.json")
        for t in row["trace"]:
            verify(t)
    assert len(decision_ids) == replay["real_model_calls"]
    axis_replay = read(DEST / "axis-readout.json")
    assert axis_replay["checkpoint"] == checkpoint
    for row in axis_replay["rows"]:
        for trace in (row["ruler"], *row["axis_readings"]):
            verify(trace)
    replay_calls = replay["real_model_calls"] + axis_replay["calls"]
    assert len(decision_ids) == replay_calls
    disputed = read(DEST / "disputed-frame.json")
    assert disputed["checkpoint"] == checkpoint
    for result in disputed["outcomes"]:
        for t in result["trace"]:
            verify(t)
    disputed_calls = sum(r["model_calls"] for r in disputed["outcomes"])
    replay_calls += disputed_calls
    clock = read(OUT / "clock-screen.json")
    rows = []
    pictures = {}
    common = None
    for case, label in CASES.items():
        folder = ROOT / ("optical-window-" + case)
        fault = case.endswith("fault")
        name = "interval-audit.json" if fault else "bearing-audit.json"
        audit = read(folder / name)
        result = read(folder / "result.json")
        proof = (
            read(folder / "tensor-profile.json")
            if (folder / "tensor-profile.json").exists()
            else None
        )
        mech = read(folder / "mechanics.json")
        frames = read(folder / "replay.json")
        if proof is None:
            # The original post-run audit failed while replaying the refused segment.
            # The scanner, controller, camera and model receipts survived.
            assert (
                case == "liu-8-confirmed"
                and audit["observed_refusal"]["effect"] == "none"
            )
        else:
            assert (
                proof["local_model_sha256"] == checkpoint
                and digest(folder / name) == proof["audit_sha256"]
            )
        for fn, h in audit["source_sha256"].items():
            assert digest(folder / fn) == h
        for trace in result["trace"]:
            verify(trace)
        actual = mech["bearing_gravity"]["stiffness_nm_rad"]
        target = clock["setting_housing_stiffness_nm_rad"][
            "0000" if case == "baseline" else clock["selected_best"]
        ]
        np.testing.assert_allclose(actual, target, rtol=1e-12)
        load = [
            mech[k]
            for k in (
                "focus_local_process_force_n",
                "focus_guide_compliance_yz_mm_n",
                "focus_guide_force_ceiling_n",
            )
        ]
        if common is None:
            common = load
        assert load == common and result["installation_evidence"]["admitted"]
        moves = result["arm_moves"]
        assert all(m["lease"] for m in moves)
        if case == "liu-8-confirmed":
            assert all(m["state"] == "completed" for m in moves[:-1])
            assert moves[-1]["state"] == "failed" and moves[-1]["effect"] == "none"
        else:
            assert all(m["state"] == "completed" for m in moves)
        streams = [c["result"] for c in result["calls"] if c["name"] == "stream_frames"]
        first, last = streams[0][0], streams[-1][-1]
        assert result["answer"]["frame_id"] == last["frame_id"]
        picture_paths = [
            folder / "frames" / (f["frame_id"] + ".png") for f in (first, last)
        ]
        for path, frame in zip(picture_paths, (first, last), strict=True):
            assert digest(path) == frame["sha256"]
        field = result["transmission"]["field"]
        assert field == (
            "liu-row-" + case.split("-")[1] if case.startswith("liu-") else "zeiss-lls7"
        )
        outcome = result["answer"]["outcome"]
        knobs = sorted(
            {c["args"]["knob"] for c in result["calls"] if c["name"] == "turn_knob"}
        )
        visual = None
        if fault:
            assert audit["exercised"] and audit["moves_after"] == 0
            assert audit["moves_before"] == len(moves) and outcome == "unresolved"
        elif outcome in ("done", "exposure_limited"):
            visual = read(folder / "visual-audit.json")
            assert visual["passed"] and result["passed"]
            assert knobs == ["focus", "light", "stage_x", "stage_y"]
            assert visual["frames"] == len(frames["frames"])
            if outcome == "exposure_limited":
                assert visual["exposure_limit_evidence"]["sufficient"]
        if case in ("selected", "liu-8-band", "liu-17"):
            pictures[case] = picture_paths
        rows.append(
            dict(
                case=case,
                label=label,
                field=field,
                outcome=outcome,
                reason=result["answer"]["reason"],
                moves=len(moves),
                knobs=knobs,
                frames=len(frames["frames"]),
                moving_frames=frames["during_motion"],
                model_calls=len(result["trace"]),
                axis_calls=sum("axis" in t for t in result["trace"]),
                final_peak_dn=last["peak_dn"],
                center_px=visual["final_xy_error_px"] if visual else None,
                focus_sections=visual["final_z_error_sections"] if visual else None,
                guide_peak_n=audit.get("max_guide_radial_n"),
                audit_sha256=digest(folder / name),
                model_checkpoint_attested=proof is not None,
                late_reply=audit.get("decision_at_injection"),
                moves_after_fault=audit.get("moves_after"),
                source_stack_sha256=visual["source_stack_sha256"] if visual else None,
            )
        )
    fig = plt.figure(figsize=(11.7, 8.3), facecolor="white")
    fig.text(
        0.06,
        0.93,
        "Four-knob inspections on the selected arm",
        fontsize=21,
        weight="bold",
        color="#163a46",
    )
    fig.text(
        0.06,
        0.88,
        "Live Qwen2.5-VL 3B    /    Recorded specimen volumes    /    Simulated 10 N process load",
        fontsize=11,
    )
    for i, (case, paths) in enumerate(pictures.items()):
        row = next(r for r in rows if r["case"] == case)
        x = 0.06 + i * 0.31
        fig.text(x, 0.80, row["label"], size=12, weight="bold")
        for j, path in enumerate(paths):
            ax = fig.add_axes([x + j * 0.135, 0.56, 0.123, 0.19])
            with Image.open(path) as im:
                ax.imshow(
                    np.asarray(im),
                    cmap="gray",
                    vmin=0,
                    vmax=4095,
                    interpolation="nearest",
                )
            ax.axis("off")
            ax.set_title(("Initial", "Final")[j], fontsize=9)
        fig.text(x, 0.515, f'Final peak {row["final_peak_dn"]:,} counts', size=10)
    ax = fig.add_axes([0.06, 0.19, 0.88, 0.26])
    ax.axis("off")
    table = ax.table(
        cellText=[
            [
                r["label"],
                r["outcome"].replace("_", " "),
                r["moves"],
                r["frames"],
                r["model_calls"],
            ]
            for r in rows
        ],
        colLabels=["Episode", "Outcome", "Leased moves", "Frames", "Model calls"],
        colWidths=[0.39, 0.20, 0.15, 0.12, 0.14],
        cellLoc="left",
        colLoc="left",
        bbox=[0, 0, 1, 1],
    )
    table.auto_set_font_size(False)
    table.set_fontsize(10)
    for (i, j), cell in table.get_celld().items():
        cell.set_edgecolor("white")
        cell.set_facecolor("#d7e7e9" if i == 0 else "#eff5f5" if i % 2 else "white")
    fig.text(
        0.06,
        0.115,
        "All images use the same 0–4095 count scale. The final exposure target is 2200–3100 counts.",
        size=11,
    )
    fig.text(
        0.06,
        0.065,
        "The camera disconnects were injected during two live requests. Read the episode receipts for the replies and subsequent motion.",
        size=9,
    )
    with PdfPages(DEST / "optical-review.pdf") as pdf:
        pdf.savefig(fig)
        plt.close(fig)
        details = plt.figure(figsize=(11.7, 8.3))
        details.text(
            0.06,
            0.93,
            "Illumination travel and spot readback",
            fontsize=21,
            weight="bold",
            color="#163a46",
        )
        details.text(
            0.06,
            0.88,
            "Liu field 8 illumination adjustment   /   Three recorded fields for the localization comparison",
            fontsize=11,
        )
        ax = details.add_axes([0.09, 0.43, 0.38, 0.31])
        field8 = read(ROOT / "optical-window-liu-8-band/result.json")
        gains = [
            c["result"]
            for c in field8["calls"]
            if c["name"] == "turn_knob" and c["args"]["knob"] == "light"
        ]
        xs, ys = [], []
        for gain in gains:
            angle = gain["dial_deg"]
            burst = next(
                c["result"]
                for c in field8["calls"]
                if c["name"] == "stream_frames"
                and field8["transmission"]["exposure_dials"][
                    c["result"][-1]["frame_id"]
                ]["light"]
                == angle
            )
            xs.append(angle)
            ys.append(burst[-1]["peak_dn"])
        xx = np.linspace(50, 65)
        ax.plot(
            xx,
            ys[0] * 2 ** ((xx - xs[0]) / 50),
            color="#315863",
            label="Measured gain projection",
        )
        ax.axhspan(2200, 3100, color="#d6ebe2", alpha=0.7, label="Required band")
        ax.scatter(xs, ys, color="#ba593b", s=36, label="Camera observations", zorder=4)
        ax.set(
            xlabel="Illumination dial readback (degrees)",
            ylabel="Peak detector counts",
            ylim=(1850, 3150),
            title="Gain on the selected arm",
        )
        ax.legend(fontsize=8, loc="upper left")
        ax = details.add_axes([0.60, 0.43, 0.32, 0.31])
        methods = ("ruler", "conditional", "focus-checked")
        left = np.zeros(len(methods))
        recorded = [r for r in axis_replay["rows"] if r["truth_xy"] is not None]
        for status, label, color in (
            ("within 1.5 px", "Within 1.5 px", "#297979"),
            ("wrong location", "Outside tolerance", "#bc6748"),
            ("hold", "Hold", "#b8c7ca"),
        ):
            counts = [
                sum(r["scores"][m]["status"] == status for r in recorded)
                for m in methods
            ]
            ax.barh(
                ["Ruler", "Add charts", "Check focus"],
                counts,
                left=left,
                color=color,
                label=label,
            )
            for i, count in enumerate(counts):
                if count:
                    ax.text(
                        left[i] + count / 2,
                        i,
                        str(count),
                        ha="center",
                        va="center",
                        fontsize=9,
                    )
            left += counts
        ax.set(
            xlabel="Recorded exposures",
            title="Camera estimates against source position",
            xlim=(0, 24),
        )
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.26), ncol=3, fontsize=7)
        details.text(
            0.07,
            0.27,
            "The previous 65° wrist request required 65.044° upstream. The drive rejected it before motion.",
            fontsize=12,
        )
        details.text(
            0.07,
            0.20,
            f'The revised adjustment used {gains[-1]["shaft_deg"]:.2f}° measured shaft angle and reached {ys[-1]} counts.',
            fontsize=12,
        )
        details.text(
            0.07,
            0.13,
            "The two remaining ruler errors occurred during axial scanning. Neither exposure was used for a stage correction.",
            fontsize=10,
        )
        details.text(
            0.07,
            0.075,
            "Separate replay on the disputed image recovered the spot at a settled pose. A 0.5° dial change stopped the readback.",
            fontsize=10,
        )
        pdf.savefig(details)
        plt.close(details)
    write_json(
        DEST / "campaign.json",
        dict(
            episodes=rows,
            total_episode_calls=len(decision_ids) - replay_calls,
            axis_replay_calls=axis_replay["calls"],
            axis_replay_sha256=digest(DEST / "axis-readout.json"),
            replay_calls=replay["real_model_calls"],
            disputed_calls=disputed_calls,
            disputed_sha256=digest(DEST / "disputed-frame.json"),
            replay_sha256=digest(DEST / "decision-replay.json"),
            model_sha256=checkpoint,
            figure_sha256=digest(DEST / "optical-review.pdf"),
            applied_force_n=common[0],
        ),
    )


if __name__ == "__main__":
    review()
