"""Reconcile the two-axis bench and the arm force, clocking and real-model trials."""

import hashlib
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np

from joint_mount_chd_bearing_audit import ROOT as LIVE
from joint_mount_chd_force_envelope import score
from joint_mount_chd_tilt_bench import OUT, SOURCE, matrix, write_json
from ollama_decision import receipt

NAMES = (
    "bearing-tensor-stiff",
    "bearing-tensor-weak",
    "bearing-tensor-four-stiff",
    "bearing-tensor-four-weak",
    "bearing-tensor-four-selected",
    "bearing-tensor-four-weak-status",
    "bearing-tensor-four-selected-status",
)


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def review():
    fitted = read(OUT / "synthetic-validation.json")
    heads = read(OUT / "head-validation.json")
    service = read(OUT / "socket-transfer.json")
    whole = read(OUT / "repeat-joint-screen.json")
    clock = read(OUT / "clock-screen.json")
    assert fitted["source_sha256"] == digest(SOURCE)
    for source in (service, whole, clock):
        assert source["worksheet_campaign_sha256"] == digest(
            OUT / "synthetic-validation.json"
        )
    assert (
        read(OUT / "example-reduction.json")["blocks"]
        == heads["weak-diagonal"]["blocks"]
    )
    ids = set()
    live = []
    common_load = None
    status_prompt = None
    for name in NAMES:
        folder = LIVE / name
        proof = read(folder / "tensor-profile.json")
        a = read(folder / "bearing-audit.json")
        assert proof["audit_sha256"] == digest(folder / "bearing-audit.json")
        assert proof["worksheet_campaign_sha256"] in {
            digest(OUT / "live-input-fit.json"),
            digest(OUT / "synthetic-validation.json"),
        }
        for file, h in a["source_sha256"].items():
            assert digest(folder / file) == h
        result = read(folder / "result.json")
        if "four" in name:
            load = tuple(
                a[key]
                for key in (
                    "focus_process_force_n",
                    "focus_guide_compliance_yz_mm_n",
                    "focus_guide_force_ceiling_n",
                )
            )
            if common_load is None:
                common_load = load
            assert load == common_load
        if name.endswith("-status"):
            assert proof["explicit_status_prompt"]
            prefix, state_json = result["trace"][0]["prompt"].split("{", 1)
            state = json.loads("{" + state_json)
            assert state["pending"] == ["survey_focus"] and state["hardware_fault"] is None
            if status_prompt is None:
                status_prompt = prefix
            assert prefix == status_prompt
        for row in result["trace"]:
            reply = receipt(row["reply"])
            assert (
                reply["result_id"] == row["result_id"]
                and reply["resolved_models"] == ["qwen2.5vl:3b"]
                and reply["result_id"] not in ids
            )
            ids.add(reply["result_id"])
        kind = "stiff" if "stiff" in name else "weak-diagonal"
        nominal = (
            matrix(heads[kind]["blocks"]["A-cold"]["nominal_compliance_urad_nm"]) * 1e-6
        )
        K = np.tile(125000.0 * np.eye(2), (4, 1, 1))
        K[0] = np.linalg.inv(nominal)
        if "four" in name:
            K[:] = K[0]
        if "-selected" in name:
            K = np.array(
                clock["setting_housing_stiffness_nm_rad"][clock["selected_best"]]
            )
        np.testing.assert_allclose(K, a["simulated_bearing_nm_rad"], rtol=1e-12)
        live.append(
            dict(
                case=name,
                profile=proof["profile"]
                + (" (status)" if proof.get("explicit_status_prompt") else ""),
                outcome=a["outcome"],
                reason=result["answer"]["reason"],
                final_model_action=result["trace"][-1]["action"],
                final_model_reply=result["trace"][-1]["reply"]["message"]["content"],
                operations=a["leased_operations"],
                frames=a["frames"],
                calls=a["model_calls"],
                optics=a["optical"],
                max_guide_n=a["max_guide_radial_n"],
                audit_sha256=proof["audit_sha256"],
            )
        )
    for label, stats in whole["summary"].items():
        assert stats == score([r for r in whole["cases"] if r["group"] == label])
    for label, stats in clock["training"].items():
        assert stats == score(
            [r for r in clock["cases"] if r["group"] == label and "/" in r["direction"]]
        )
    for label, stats in clock["holdout"].items():
        assert stats == score(
            [
                r
                for r in clock["cases"]
                if r["group"] == label and "/" not in r["direction"]
            ]
        )

    def title(fig, name, sub):
        fig.text(0.07, 0.92, name, fontsize=21, weight="bold", color="#173641")
        fig.text(0.07, 0.865, sub, fontsize=11, color="#395561")

    plt.rcParams.update(
        {"font.size": 10, "axes.spines.top": False, "axes.spines.right": False}
    )
    with PdfPages(OUT / "tilt-review.pdf") as pdf:
        fig = plt.figure(figsize=(11.7, 8.3))
        title(
            fig,
            "A bearing can look stiff on both housing axes",
            "CHD-20-100 candidate  /  proposed first-article test  /  all instrument readings on this sheet are synthetic",
        )
        ax = fig.add_axes([0.055, 0.40, 0.40, 0.34], projection="polar")
        t = np.linspace(0, 2 * np.pi, 361)
        n = np.c_[np.cos(t), np.sin(t)]
        for name, color in (("stiff", "#217477"), ("weak-diagonal", "#bc5b36")):
            c = matrix(heads[name]["blocks"]["A-cold"]["nominal_compliance_urad_nm"])
            ax.plot(
                t,
                1000 / np.einsum("ni,ij,nj->n", n, c, n),
                color=color,
                lw=2,
                label=name,
            )
        ax.plot(t, np.full_like(t, 125), color="#27354a", ls="--", label="125k target")
        ax.set_yticks([100, 150, 200])
        ax.set_ylim(0, 250)
        ax.tick_params(labelsize=8)
        ax.set_title(
            "Stiffness along the applied moment\n(thousand N·m/rad)",
            fontsize=12,
            pad=10,
        )
        ax.legend(loc="lower center", bbox_to_anchor=(0.5, -0.25), ncol=3, fontsize=8)
        ax = fig.add_axes([0.55, 0.42, 0.37, 0.30])
        names = ("weak-diagonal", "at-threshold", "stiff")
        for i, name in enumerate(names):
            lo, hi = (
                np.array(
                    heads[name]["blocks"]["A-cold"]["weak_axis_stiffness_bounds_nm_rad"]
                )
                / 1000
            )
            ax.plot([lo, hi], [i, i], color="#20757a", lw=5, solid_capstyle="round")
        ax.axvline(125, color="#27354a", ls="--")
        ax.set(
            yticks=range(3),
            yticklabels=["Weak", "At target", "Stiff"],
            xlabel="Weakest stiffness (thousand N·m/rad)",
            title="Cold first installation",
        )
        fig.text(
            0.07,
            0.26,
            "The relative angle measurement must see differential motion.",
            weight="bold",
            fontsize=15,
        )
        fig.text(
            0.07,
            0.20,
            "A 35% loss of differential sensitivity made the weak synthetic joint pass the load-only fit. The rotor-only reference check caught it.",
        )
        fig.text(
            0.07,
            0.15,
            "The bench worksheet uses 180 combined-load readings and 80 independent head checks over two remounts and two thermal states.",
        )
        fig.text(
            0.07,
            0.08,
            "Supplier approval, physical fixtures, instrument calibration, allowed bearing moments and measured serial-specific curves are pending.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = plt.figure(figsize=(11.7, 8.3))
        title(
            fig,
            "Bearing orientation changes the guide reaction",
            "Four copies of the same synthetic weak-axis compliance  /  fixed arm geometry  /  two signed focus insertions",
        )
        ax = fig.add_axes([0.08, 0.52, 0.84, 0.25])
        groups = sorted(
            clock["training"], key=lambda k: clock["training"][k]["max_radial_n"]
        )
        y = [clock["training"][k]["max_radial_n"] for k in groups]
        ax.bar(
            groups,
            y,
            color=[
                (
                    "#247778"
                    if k == groups[0]
                    else "#ae5d44" if k == groups[-1] else "#a5bdc4"
                )
                for k in groups
            ],
        )
        ax.set(
            ylabel="Maximum guide reaction (N)",
            xlabel="Bearing orientation at joints 1–4   (0 = baseline, 1 = +90°)",
        )
        ax.axhline(20, ls="--", color="#7b4537")
        ax.tick_params(axis="x", labelsize=8)
        ax = fig.add_axes([0.08, 0.185, 0.83, 0.215])
        ax.axis("off")
        tab = ax.table(
            cellText=[
                [r["profile"], r["outcome"], r["operations"], r["frames"], r["calls"]]
                for r in live
            ],
            colLabels=[
                "Live Qwen microscope test",
                "Outcome",
                "Leased moves",
                "Frames",
                "Model calls",
            ],
            colWidths=[0.36, 0.19, 0.18, 0.14, 0.13],
            cellLoc="left",
            colLoc="left",
            bbox=[0, 0, 1, 1],
        )
        tab.auto_set_font_size(False)
        tab.set_fontsize(9)
        for (r, c), cell in tab.get_celld().items():
            cell.set_edgecolor("white")
            cell.set_facecolor("#dce9ec" if r == 0 else "#f0f5f6" if r % 2 else "white")
        best, worst = clock["selected_best"], clock["selected_worst"]
        fig.text(
            0.08,
            0.13,
            f'Held-out peak guide reactions were {clock["holdout"][best]["max_radial_n"]:.2f} N for {best} and {clock["holdout"][worst]["max_radial_n"]:.2f} N for {worst}.',
            fontsize=12,
        )
        fig.text(
            0.08,
            0.075,
            "These are simulated changes in stiffness orientation. Mechanical clocking, cable clearance and controller zero require first-article checks.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)
        selection = read(OUT / "selected-arrangement.json")
        geom = read(OUT / "blender-readback.json")
        assert selection["selection_source_sha256"] == digest(OUT / "clock-screen.json")
        assert selection["selected_step_sha256"] == digest(
            OUT / "selected-arm.step"
        ) and geom["selected_blend_sha256"] == digest(OUT / "selected-arm.blend")
        assert (
            selection["step_solids"] == geom["verified_meshes"] == 231
            and geom["max_vertex_error_mm"] < 0.001
        )
        fig = plt.figure(figsize=(11.7, 8.3))
        title(
            fig,
            "Internal motor orientations for the focus pickup",
            "Selected simulation configuration  /  reference focus pose  /  unchanged rotary, straight-link and elbow interfaces",
        )
        ax = fig.add_axes([0.035, 0.14, 0.66, 0.64])
        picture = plt.imread(OUT / "selected-arm.png")
        height, width = picture.shape[:2]
        ax.imshow(picture)
        ax.axis("off")
        for marker, offset in zip(
            geom["weak_axis_markers"],
            [(-35, 8), (-32, 16), (-20, 28), (25, 18)],
            strict=True,
        ):
            coords = np.array(marker["image_xy_fraction"]) * [width, height]
            ax.plot(coords[[0, 2], 0], coords[[0, 2], 1], color="#e89138", lw=2)
            ax.annotate(
                f'J{marker["joint"]}',
                xy=coords[1],
                xytext=offset,
                textcoords="offset points",
                weight="bold",
                color="#193b48",
                bbox=dict(facecolor="white", alpha=0.9, edgecolor="none", pad=2),
                arrowprops=dict(arrowstyle="-", color="#204453", lw=0.9),
            )
        fig.text(0.70, 0.70, "Housing clock change", weight="bold", fontsize=13)
        for i, r in enumerate(selection["joints"]):
            fig.text(
                0.70,
                0.63 - i * 0.059,
                f'Joint {r["joint"]}       {r["internal_clock_change_deg"]:+d}°',
                fontsize=12,
            )
        fig.text(
            0.70,
            0.33,
            "Orange lines show the projected\nweak transverse axis of the\nsynthetic bearing at each joint.",
            fontsize=11,
            linespacing=1.5,
        )
        fig.text(
            0.07,
            0.075,
            "The nominal mounting model clears at 0° and 90°. Rear connector, harness routing, encoder zero and factory-approved clocking require hardware verification.",
            fontsize=9,
        )
        pdf.savefig(fig)
        fig.savefig(OUT / "selected-arrangement.png", dpi=140)
        plt.close(fig)
    files = (
        "worksheet/readings.csv",
        "worksheet/head-checks.csv",
        "worksheet/budget.json",
        "synthetic-validation.json",
        "head-validation.json",
        "socket-transfer.json",
        "repeat-joint-screen.json",
        "clock-screen.json",
        "tilt-review.pdf",
        "bench-equipment.csv",
        "instrument-budget-screen.csv",
        "selected-arrangement.json",
        "selected-arrangement.png",
        "blender-readback.json",
        "selected-arm.step",
        "selected-arm.blend",
    )
    write_json(
        OUT / "campaign.json",
        dict(
            physically_validated=False,
            live=live,
            real_model_calls=len(ids),
            force_replays=sum(len(p["cases"]) for p in service["profiles"])
            + len(whole["cases"])
            + len(clock["cases"]),
            source_sha256={name: digest(OUT / name) for name in files},
        ),
    )


if __name__ == "__main__":
    review()
