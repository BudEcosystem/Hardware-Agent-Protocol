"""Evaluate the enrolled native-grid and parked-field episodes and render their evidence."""

from datetime import datetime
import math
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from PIL import Image

from joint_mount_chd_identity_review import profile
from joint_mount_chd_lateral_audit import enrollment
from joint_mount_chd_lateral_trial import DEST
from joint_mount_chd_optics_review import camera_video
from joint_mount_chd_parked_audit import verify
from joint_mount_chd_parked_trial import CASES as PARKED
from joint_mount_chd_registered_grid_trial import CASES as GRID
from joint_mount_chd_registered_grid_audit import verify_grid
from joint_mount_chd_strip_audit import ROOT, digest, read, receipt
from joint_mount_chd_tilt_bench import write_json


def results(names=None, destination=None):
    rows = []
    ids = set()
    for name in names if names is not None else [*GRID, *PARKED]:
        folder = ROOT / name
        path, pin = enrollment(folder)
        spec = read(path)
        task = spec["cases"][name]
        live = read(folder / "result.json")
        actual = live["transmission"]["field"]
        profile(folder, actual, "site-profile.json")
        for t in live["trace"]:
            uid = receipt(t["reply"])["result_id"]
            assert uid not in ids and uid == t["result_id"]
            assert datetime.fromisoformat(
                t["reply"]["created_at"]
            ) > datetime.fromisoformat(spec["time"])
            ids.add(uid)
        guard = verify(folder) if (folder / "parked-gate.json").exists() else None
        vis = (
            read(folder / "visual-audit.json") if not guard or guard["released"] else {}
        )
        if vis:
            mech = read(folder / "bearing-audit.json")
            assert live["passed"] == vis["passed"] == mech["inspection_passed"]
            assert all(
                digest(folder / k) == h for k, h in mech["source_sha256"].items()
            )
        verify_grid(folder, live)
        if not (folder / "inspection.mp4").exists():
            camera_video(folder)
        grid = read(folder / "detector-sampling.json")
        rows.append(
            dict(
                case=name,
                required=task["field"],
                installed=actual,
                enrollment_sha256=pin,
                grade=live["passed"],
                outcome=live["answer"]["outcome"],
                reason=live["answer"]["reason"],
                xy=vis.get("final_xy_error_px"),
                z=vis.get("final_z_error_sections"),
                peak=vis.get("final_peak_dn"),
                frames=len(live["transmission"]["exposure_dials"]),
                operations=len(live["arm_moves"]),
                calls=len(live["trace"]),
                provider=live["trace"][0]["provider"],
                model=live["model"],
                parked=guard,
                sections=grid["sections"],
                winning_section=grid.get("winning_section"),
                sha256={p.name: digest(p) for p in folder.iterdir() if p.is_file()},
            )
        )
    write_json(destination or DEST / "integrated-results.json", rows)
    return rows


def review(rows):
    with PdfPages(DEST / "integrated-review.pdf") as pdf:
        fig, axes = plt.subplots(1, 2, figsize=(11.7, 8.3))
        fig.subplots_adjust(left=0.08, right=0.96, bottom=0.35, top=0.76, wspace=0.32)
        fig.suptitle(
            "Testing an exposure limit at native detector positions",
            x=0.05,
            y=0.94,
            ha="left",
            fontsize=20,
        )
        for ax, row in zip(axes, rows[:2], strict=True):
            s = row["sections"]
            ax.plot(
                [r["section"] for r in s],
                [r["median_peak_dn"] for r in s],
                "o-",
                color="#007a75",
            )
            ax.set(
                title=row["installed"],
                xlabel="Native focus section relative to home",
                ylabel="Median peak of three shutters (DN)",
            )
            ax.grid(alpha=0.18)
        fig.text(
            0.07,
            0.24,
            "Liu row 13 recovered sufficient exposure and passed the independent specimen grade.",
            fontsize=13,
        )
        fig.text(
            0.07,
            0.18,
            "Zeiss AC−155 stopped when a shutter failed the centering check on the last scanned section.",
            fontsize=12,
        )
        fig.text(
            0.07,
            0.12,
            "The earlier exposure-limit result on AC−155 was correct. The stricter scan leaves that task unresolved.",
            fontsize=12,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig, axes = plt.subplots(2, 3, figsize=(11.7, 8.3))
        fig.subplots_adjust(left=0.20, right=0.87, top=0.82, bottom=0.24, hspace=0.41)
        fig.suptitle(
            "Can the microscope detect a substituted field before moving?",
            x=0.05,
            y=0.94,
            ha="left",
            fontsize=19,
        )
        for axs, row in zip(axes, rows[2:], strict=True):
            folder = ROOT / row["case"]
            g = read(folder / "parked-gate.json")
            for j, (ax, f, s) in enumerate(
                zip(axs, g["frames"], g["shutters"], strict=True)
            ):
                with Image.open(folder / "frames" / (f + ".png")) as im:
                    ax.imshow(
                        im, interpolation="nearest", cmap="gray", vmin=0, vmax=500
                    )
                ax.set(
                    xticks=[], yticks=[], title=f"Shutter {j + 1}   gap {s['gap']:.3f}"
                )
            axs[0].set_ylabel(
                row["installed"] + "\n" + ("released" if g["released"] else "held"),
                fontsize=12,
            )
        fig.text(
            0.08,
            0.15,
            "Both work orders requested Liu row 8. Each image was scored against six enrolled fields at parked dials.",
            fontsize=12,
        )
        fig.text(
            0.08,
            0.10,
            "The substituted field stopped after three exposures and zero arm operations. All gaps are dimensionless.",
            fontsize=12,
        )
        fig.text(
            0.08,
            0.05,
            "Displayed on the same 0–500 DN scale. Physical specimen identity requires a traceable slide or carrier.",
            fontsize=10,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    review(results())
