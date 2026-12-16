"""Replay the enrolled marked-site microscope trials and render the recorded evidence."""

from datetime import datetime

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
from scipy.ndimage import gaussian_filter, maximum_filter

from bead_volume import FIELDS, SCALE
from joint_mount_chd_identity_review import profile
from joint_mount_chd_site_audit import PIN, TRANSFER_PIN, filtered, shutter_report
from joint_mount_chd_site_enrollment import DEST, MANIFEST, verified
from joint_mount_chd_site_transfer import FILE, frozen
from joint_mount_chd_strip_audit import ROOT, burst_for, digest, read, receipt
from joint_mount_chd_tilt_bench import write_json
from rack_bead_focus import bracketed_focus


def original_scan():
    folder = ROOT / "strip-readout-zeiss-fw040"
    live = read(folder / "result.json")
    assert live["answer"]["reason"] == "spot peak outside acquired bracket"
    mark = verified()["cases"]["site-focus-fw040"]["mark"]["xy"]
    dataset = FIELDS["zeiss-fw040"]
    source = read(dataset.folder / "source.json")
    center = np.array(source["reference_center_xyz"])
    loc = (center - source["crop_origin_xyz"])[::-1]
    z = center[2]
    with np.load(dataset.folder / "volume.npz") as archive:
        voxels = archive["zyx"]
    smooth = gaussian_filter(voxels.astype(float), 1)
    around = tuple(slice(i - 1, i + 2) for i in loc)
    evidence = dict(
        crop_zyx=loc.tolist(),
        label_xyz=center.tolist(),
        raw_dn=int(voxels[tuple(loc)]),
        smoothed_dn=float(smooth[tuple(loc)]),
        local_3d_maxima_in_3x3x3=int(
            np.count_nonzero((smooth == maximum_filter(smooth, size=3))[around])
        ),
    )
    stack, dial = [], []
    for row in live["answer"]["focus_samples"]:
        _, raw = burst_for(folder, live, row["frame_ids"][-1])
        stack.append([filtered(f) for f in raw])
        dial.append(row["dial_deg"])
    stack = np.asarray(stack)
    assert stack.shape == (7, 3, 48, 48)
    xy = [
        [np.unravel_index(a.argmax(), a.shape)[::-1] for a in batch] for batch in stack
    ]
    strongest = np.median(stack.max(axis=(-1, -2)), axis=1)
    x, y = mark
    samples = np.median(stack, axis=1)
    sensitivity = np.full((7, 7), np.nan)
    for j, dy in enumerate(range(-3, 4)):
        for i, dx in enumerate(range(-3, 4)):
            series = samples[:, y + dy, x + dx]
            if np.argmax(series) in (0, 6) or np.ptp(series) < 8:
                continue
            target = bracketed_focus(dict(zip(dial, series, strict=True)))
            sensitivity[j, i] = dataset.home[2] + SCALE[2] * target - z
    data = dict(
        dial_deg=dial,
        fixed_dn=samples[:, y, x].tolist(),
        global_dn=strongest.tolist(),
        strongest_xy=np.median(xy, axis=1).tolist(),
        mark_px=mark,
        label_check=evidence,
        coarse_z_error_sections=[
            [None if np.isnan(v) else float(v) for v in row] for row in sensitivity
        ],
    )
    return data, samples, sensitivity


def episodes():
    assert digest(MANIFEST) == PIN and digest(FILE) == TRANSFER_PIN
    cohorts = [verified(), read(FILE)]
    assert {k: v for k, v in cohorts[1].items() if k != "time"} == frozen()
    rows, ids = [], set()
    for spec in cohorts:
        for case, task in spec["cases"].items():
            folder = ROOT / case
            field = task["field"]
            profile(folder, field, "site-profile.json")
            cfg = read(folder / "site-profile.json")
            assert cfg["checkpoint"] == spec.get("model", spec.get("checkpoint"))
            assert cfg["reference_mechanics_sha256"] == spec.get(
                "reference_mechanics", spec.get("mechanics")
            )
            live = read(folder / "result.json")
            a, v = [
                read(folder / f) for f in ("bearing-audit.json", "visual-audit.json")
            ]
            shutter_report(folder, live)
            assert all(
                digest(folder / key) == h for key, h in a["source_sha256"].items()
            )
            assert a["outcome"] == v["outcome"] == live["answer"]["outcome"]
            assert a["inspection_passed"] == v["passed"] == live["passed"]
            assert a["frames"] == v["frames"] and len(live["trace"]) == a["model_calls"]
            for t in live["trace"]:
                assert (
                    receipt(t["reply"])["result_id"] == t["result_id"]
                    and t["result_id"] not in ids
                )
                assert datetime.fromisoformat(
                    t["reply"]["created_at"]
                ) > datetime.fromisoformat(spec["time"])
                assert t["reply"]["model"] == v["model"]
                ids.add(t["result_id"])
            rows.append(
                dict(
                    case=case,
                    field=field,
                    passed=v["passed"],
                    outcome=v["outcome"],
                    reason=v["reason"],
                    model=v["model"],
                    calls=a["model_calls"],
                    operations=a["leased_operations"],
                    frames=a["frames"],
                    moving=a["moving_frames"],
                    xy_px=v["final_xy_error_px"],
                    z_sections=v["final_z_error_sections"],
                    max_socket_mm=v["max_loaded_socket_error_mm"],
                    replay_rms_dn=a["max_rms_dn"],
                    final_peak_dn=v["final_peak_dn"],
                    sha256={
                        p.name: digest(p)
                        for p in sorted(folder.iterdir())
                        if p.is_file()
                    },
                )
            )
    return rows


def review():
    rows = episodes()
    scan, images, sensitivity = original_scan()
    write_json(DEST / "results.json", dict(original_fw040=scan, episodes=rows))
    with PdfPages(DEST / "marked-site-review.pdf") as pdf:
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.06,
            0.93,
            "Why whole-field autofocus missed FW−040",
            size=21,
            weight="bold",
        )
        fig.text(
            0.06,
            0.875,
            "Three stationary shutters per plane, replayed from the original unmarked HMS scan.",
            size=12,
        )
        for i, plane in enumerate((0, 2, 4, 6)):
            ax = fig.add_axes([0.055 + i * 0.233, 0.57, 0.205, 0.25])
            ax.imshow(
                images[plane], vmin=0, vmax=100, cmap="gray", interpolation="nearest"
            )
            ax.scatter(
                *scan["mark_px"],
                s=66,
                facecolors="none",
                edgecolors="#5cfcec",
                linewidth=1,
            )
            ax.plot(*scan["strongest_xy"][plane], "+", color="orange")
            ax.axis("off")
            ax.set_title(f"{scan['dial_deg'][plane]:.1f}°")
        ax = fig.add_axes([0.085, 0.16, 0.40, 0.31])
        for k, label in (
            ("fixed_dn", "At the mark"),
            ("global_dn", "Brightest in frame"),
        ):
            ax.plot(scan["dial_deg"], scan[k], "o-", label=label)
        ax.set(
            xlabel="Measured focus dial (degrees)",
            ylabel="Signal above background (DN)",
        )
        ax.legend(frameon=False)
        ax = fig.add_axes([0.59, 0.16, 0.31, 0.31])
        limit = np.nanmax(abs(sensitivity))
        im = ax.imshow(
            sensitivity,
            cmap="RdBu_r",
            vmin=-limit,
            vmax=limit,
            origin="lower",
            extent=[-3.5, 3.5, -3.5, 3.5],
        )
        ax.set(
            xlabel="Mark offset X (pixels)",
            ylabel="Mark offset Y (pixels)",
            title="Coarse focus error (source sections)",
        )
        fig.colorbar(im, ax=ax)
        fig.text(
            0.06,
            0.047,
            "Cyan circles mark the revisit site. Orange crosses track the brightest pixel. The offset sweep reuses the same shutters.",
            size=10,
        )
        pdf.savefig(fig)
        plt.close(fig)

        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.055,
            0.915,
            "Six first attempts through the microscope twin and HMS",
            size=19,
            weight="bold",
        )
        fig.text(
            0.055,
            0.855,
            "Qwen2.5-VL 3B received fresh camera observations. The source stack supplied the independent endpoint grade.",
            size=11,
        )
        ax = fig.add_axes([0.05, 0.45, 0.90, 0.31])
        ax.axis("off")
        cells = [
            [
                r["case"].removeprefix("site-"),
                r["outcome"].replace("_", " "),
                r["calls"],
                r["frames"],
                f"{r['xy_px']:.2f}",
                f"{r['z_sections']:.2f}",
                f"{r['max_socket_mm']:.3f}",
            ]
            for r in rows
        ]
        tab = ax.table(
            cellText=cells,
            colLabels=[
                "Trial",
                "Outcome",
                "Calls",
                "Frames",
                "XY (px)",
                "Z (sections)",
                "Socket (mm)",
            ],
            colWidths=[0.19, 0.22, 0.09, 0.10, 0.11, 0.15, 0.14],
            cellLoc="left",
            colLoc="left",
            bbox=[0, 0, 1, 1],
        )
        tab.auto_set_font_size(False)
        tab.set_fontsize(10)
        lines = [
            "FW−040 used a development mark picked after inspecting the earlier sweep. Blank and unmarked controls used the same field.",
            "FW−075 and AC−155 use XY coordinates recovered from two earlier Claude/GigE shutters and the measured stage angles.",
            "Exposure limited means the endpoint met registration limits and two measured gain levels supported the exposure ceiling.",
            "For unresolved trials, XY and Z describe where motion stopped. Socket is the maximum modeled loaded socket error.",
            f"{sum(r['calls'] for r in rows)} model calls, {sum(r['operations'] for r in rows)} leased operations and {sum(r['moving'] for r in rows)} exposures during motion. All images replayed from recorded data.",
            "The arm, instrument and camera transport in these new runs were simulated. Physical repeatability and photometry remain open.",
        ]
        for i, line in enumerate(lines):
            fig.text(0.055, 0.36 - i * 0.049, line, size=10)
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    review()
