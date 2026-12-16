"""Review the raw-verified lateral returns and challenge patch specificity."""

from datetime import datetime
from os.path import relpath

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np

from joint_mount_chd_bearing_audit import ROOT
from joint_mount_chd_identity_review import profile
from joint_mount_chd_lateral import compare
from joint_mount_chd_lateral_audit import (
    PIN,
    TRANSFER_PIN,
    enrollment,
    verified_matches,
    verify_moves,
)
from joint_mount_chd_lateral_calibration import calibration
from joint_mount_chd_lateral_trial import DEST, FILE, donor_patches
from joint_mount_chd_strip_audit import read, digest, receipt, burst_for
from joint_mount_chd_tilt_bench import write_json

OLD = {
    "lateral-fs075": "revisit-fs075",
    "lateral-ac180": "revisit-ac180",
    "lateral-fw075": "return-fw075",
    "lateral-ac155": "fine-return-ac155",
}


def summarize():
    extra = DEST / "transfer.json"
    assert digest(FILE) == PIN and digest(extra) == TRANSFER_PIN
    tasks = read(FILE)["cases"] | read(extra)["cases"]
    donors = {n: donor_patches(s) for n, s in tasks.items()}
    episodes = []
    ids = set()
    different = []
    offsets = []
    matrix = []
    for name, case in tasks.items():
        folder = ROOT / name
        manifest, _ = enrollment(folder)
        spec = read(manifest)
        profile(folder, case["field"], "site-profile.json")
        cfg = read(folder / "site-profile.json")
        assert (
            cfg["checkpoint"] == spec["checkpoint"]
            and cfg["reference_mechanics_sha256"] == spec["mechanics"]
        )
        vis = read(folder / "visual-audit.json")
        mech = read(folder / "bearing-audit.json")
        live = read(folder / "result.json")
        assert vis["passed"] == mech["inspection_passed"] == live["passed"]
        assert all(digest(folder / k) == h for k, h in mech["source_sha256"].items())
        for t in live["trace"]:
            uid = receipt(t["reply"])["result_id"]
            assert (
                uid == t["result_id"]
                and uid not in ids
                and t["reply"]["model"] == vis["model"]
            )
            assert datetime.fromisoformat(
                t["reply"]["created_at"]
            ) > datetime.fromisoformat(spec["time"])
            ids.add(uid)
        verified_matches(folder, live)
        verify_moves(folder, live)
        observations = read(folder / "lateral-readback.json")
        old = read(ROOT / OLD[name] / "visual-audit.json") if name in OLD else None
        rounds = []
        for r in observations["corrections"]:
            pose = live["transmission"]["exposure_dials"]
            first = pose[r["first_frame"]][r["axis"]] - r["target_deg"]
            final = (
                pose[r.get("final_frame", r["first_frame"])][r["axis"]]
                - r["target_deg"]
            )
            rounds.append(
                dict(axis=r["axis"], initial_error_deg=first, final_error_deg=final)
            )
        checks = [o for o in observations["matches"] if o["reason"] is None]
        for o in checks:
            _, raws = burst_for(folder, live, o["frame_id"])
            xy = o["mark_xy"]
            # Only the donor image is exchanged. The correct site registration is
            # deliberately retained to measure whether appearance can identify a specimen.
            for donor, templates in donors.items():
                _, err = compare(raws, templates, xy)
                if name == donor:
                    assert err is None
                else:
                    different.append(
                        dict(
                            case=name,
                            substitution=donor,
                            frame=o["frame_id"],
                            accepted=err is None,
                        )
                    )
            for dx, dy in ((4, 0), (-4, 0), (0, 4), (0, -4)):
                _, err = compare(raws, donors[name], [xy[0] + dx, xy[1] + dy])
                offsets.append(
                    dict(
                        case=name,
                        dx=dx,
                        dy=dy,
                        frame=o["frame_id"],
                        accepted=err is None,
                    )
                )
        matrix.append(
            [
                float(min((a * b).sum() for a in donors[name] for b in donors[other]))
                for other in donors
            ]
        )
        episodes.append(
            dict(
                case=name,
                field=case["field"],
                outcome=vis["outcome"],
                reason=vis["reason"],
                passed=vis["passed"],
                old_xy=old["final_xy_error_px"] if old else None,
                old_z=old["final_z_error_sections"] if old else None,
                old_grade=old["passed"] if old else None,
                old_outcome=old["outcome"] if old else None,
                xy=vis["final_xy_error_px"],
                z=vis["final_z_error_sections"],
                peak=vis["final_peak_dn"],
                matches=len(checks),
                corrections=rounds,
                calls=len(live["trace"]),
                moves=mech["leased_operations"],
                frames=mech["frames"],
                moving=mech["moving_frames"],
                rms_dn=mech["max_rms_dn"],
                socket_mm=mech["max_lateral_mm"],
                files={p.name: digest(p) for p in folder.iterdir() if p.is_file()},
            )
        )
    challenges = dict(
        donor_order=list(donors),
        donor_correlation=matrix,
        foreign_template=different,
        shifted_mark=offsets,
    )
    write_json(DEST / "appearance-controls.json", challenges)
    write_json(DEST / "results.json", episodes)
    return episodes, challenges


def review():
    rows, checks = summarize()
    cal = calibration([r["case"] for r in rows])
    labels = [r["field"].replace("zeiss-", "").upper() for r in rows]
    with PdfPages(DEST / "lateral-review.pdf") as pdf:
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.06,
            0.91,
            "Returning a marked XY site to the optical axis",
            size=20,
            weight="bold",
        )
        fig.text(
            0.06,
            0.85,
            "The agent moves to the donor registration. A fresh image burst and downstream dial readback check each positioning step.",
            size=11,
        )
        ax = fig.add_axes([0.055, 0.43, 0.89, 0.33])
        ax.axis("off")
        body = [
            [
                lab,
                r["outcome"].replace("_", " "),
                "Pass" if r["passed"] else "Fail",
                f"{r['xy']:.3f}",
                f"{r['z']:.3f}",
                r["moves"],
                r["frames"],
            ]
            for lab, r in zip(labels, rows, strict=True)
        ]
        t = ax.table(
            cellText=body,
            colLabels=[
                "Field",
                "Submission",
                "Source grade",
                "XY (px)",
                "Z (sections)",
                "Moves",
                "Frames",
            ],
            colWidths=[0.16, 0.23, 0.16, 0.12, 0.14, 0.09, 0.10],
            bbox=[0, 0, 1, 1],
            cellLoc="left",
            colLoc="left",
        )
        t.auto_set_font_size(False)
        t.set_fontsize(11)
        notes = [
            "First four rows use four-spindle donor pairs from the Zeiss data. Last two use prior native-grid acquisitions on the Liu data.",
            "FS−075 previously stopped at a strip boundary. AC−180 previously submitted done at 1.543 pixels radial error.",
            f"{sum(r['calls'] for r in rows)} real Qwen2.5-VL calls and {sum(r['moves'] for r in rows)} leased operations. {sum(r['frames'] for r in rows)} frames independently replayed from the source volumes.",
            "The external grade still requires at most 1.5 pixels laterally and 1.25 source sections axially. Holds show the final stopped pose.",
            "The arm, stage and camera transport were simulated. The fluorescent bead volumes originated from real microscopy.",
        ]
        for j, s in enumerate(notes):
            fig.text(0.06, 0.34 - j * 0.055, s, size=10)
        pdf.savefig(fig)
        plt.close(fig)
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.06,
            0.91,
            "How much does a patch establish about specimen identity?",
            size=19,
            weight="bold",
        )
        ax = fig.add_axes([0.055, 0.27, 0.49, 0.48])
        im = ax.imshow(checks["donor_correlation"], vmin=0, vmax=1, cmap="viridis")
        ax.set(
            xticks=range(len(labels)),
            yticks=range(len(labels)),
            xticklabels=labels,
            yticklabels=labels,
            title="Minimum correlation across both donor shutters",
        )
        ax.tick_params(axis="x", labelrotation=30)
        for i, row in enumerate(checks["donor_correlation"]):
            for j, v in enumerate(row):
                ax.text(
                    j,
                    i,
                    f"{v:.2f}",
                    ha="center",
                    va="center",
                    color="black" if v > 0.64 else "white",
                    size=9,
                )
        false = sum(r["accepted"] for r in checks["foreign_template"])
        shifted = sum(r["accepted"] for r in checks["shifted_mark"])
        fig.text(0.57, 0.70, "Image and position controls", size=15, weight="bold")
        for j, t in enumerate(
            [
                f"{false} / {len(checks['foreign_template'])} foreign donor pairs passed the patch check",
                "when the specimen’s correct XY registration was retained.",
                f"{shifted} / {len(checks['shifted_mark'])} four-pixel offsets passed all shutter checks.",
                "The native peak, shape and mark jointly support a revisit.",
                "Physical slide or carrier identity needs its own evidence.",
            ]
        ):
            fig.text(0.57, 0.63 - j * 0.064, t, size=10)
        fig.text(
            0.065,
            0.095,
            "All accepted stationary observations were challenged offline. Repeated images of one field are correlated observations.",
            size=10,
        )
        pdf.savefig(fig)
        plt.close(fig)
        mat = np.asarray(cal["image_xy_px_per_stage_xy_deg"])
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.06,
            0.91,
            "Checking stage registration with independent image translation",
            size=18,
            weight="bold",
        )
        fig.text(
            0.06,
            0.85,
            "A whole-frame correlation fit measures displacement between three pairs of native exposures at fixed focus and illumination.",
            size=11,
        )
        ax = fig.add_axes([0.09, 0.23, 0.41, 0.49])
        accepted = [v for v in cal["validation"] if "residual_px" in v]
        for axis, marker in (("stage_x", "o"), ("stage_y", "^")):
            rr = [v for v in accepted if v["axis"] == axis]
            ax.scatter(
                [np.linalg.norm(v["dials_deg"]) for v in rr],
                [v["residual_px"] for v in rr],
                label=axis,
                marker=marker,
            )
        ax.legend()
        ax.set(
            xlabel="Measured stage stroke (degrees)",
            ylabel="Image displacement residual (pixels)",
            title="New shutter pairs",
        )
        fig.text(
            0.55,
            0.67,
            "Measured camera matrix (pixels / degree)",
            size=13,
            weight="bold",
        )
        for j, name in enumerate(("Image X", "Image Y")):
            fig.text(
                0.56,
                0.59 - j * 0.065,
                f"{name}     {mat[j, 0]: .5f}      {mat[j, 1]: .5f}",
                family="monospace",
                size=12,
            )
        for j, t in enumerate(
            [
                f"{len(accepted)} / {len(cal['validation'])} fresh strokes had a qualified full-frame fit.",
                f"Maximum accepted residual {max(v['residual_px'] for v in accepted):.3f} px."
                if accepted
                else "No fresh strokes met the registration criteria.",
                "Training used measurements from earlier episodes.",
                "The controller retained its commissioned nominal scale.",
            ]
        ):
            fig.text(0.55, 0.39 - j * 0.06, t, size=11)
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    review()
