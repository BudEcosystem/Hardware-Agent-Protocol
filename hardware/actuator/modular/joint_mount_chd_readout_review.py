"""Verify the two pinned real-model campaigns and render their optical evidence."""

from datetime import datetime
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
from PIL import Image

from bead_volume import CENTER, FIELDS, SCALE
from joint_mount_chd_identity_review import TRANSFER, profile
from joint_mount_chd_strip_audit import (
    DEST,
    PIN,
    ROOT,
    assess,
    burst_for,
    digest,
    prompt,
    read,
    receipt,
    strips,
)
from joint_mount_chd_tilt_bench import write_json

METER_PIN = "37fd955bb7b6a215d137c6ff6d227ff345f8f5795c5bd19951621c6f8b0fa216"


def matched_frames():
    folder = ROOT / TRANSFER
    prior = read(folder / "result.json")
    trial = read(DEST / "matched.json")
    field = FIELDS["zeiss-fs050"]
    center = read(field.folder / "source.json")["reference_center_xyz"][:2]
    legacy = [i for i, t in enumerate(prior["trace"]) if t.get("axis") == 0]
    assert len(trial) == len(legacy) == 4
    for row, i in zip(trial, legacy, strict=True):
        pair = prior["trace"][i : i + 2]
        fid = row["frame_id"]
        assert row["legacy"] == [t["result_id"] for t in pair]
        assert all(t["frame_id"] == fid for t in pair)
        assert row["legacy_outcome"] == pair[-1]["confirmed_measurement"]
        burst, raw = burst_for(folder, prior, fid)
        assert [f["sha256"] for f in burst] == row["frames"]
        meter = strips(raw)
        response = row["response"]
        assert response["result_id"] == receipt(response["reply"])["result_id"]
        answer = json.loads(response["reply"]["message"]["content"])
        assert response["strip_reading"] == answer
        assert meter == row["meter"] and response["prompt"] == prompt(meter)
        fit, detail = assess(raw, meter, answer)
        dials = prior["transmission"]["exposure_dials"][fid]
        truth = (
            CENTER
            + np.asarray(center)
            - field.home[:2]
            - SCALE[:2] * [dials["stage_x"], dials["stage_y"]]
        )
        assert fit == row["measurement"] and detail == row["detail"]
        np.testing.assert_allclose(truth, row["source_xy"], atol=1e-10, rtol=0)
        assert math.isclose(math.dist([fit["x"], fit["y"]], truth), row["error_px"])
    return [r["error_px"] for r in trial]


def summarize():
    rows = []
    for filename, pin, label, prof in (
        ("enrollment.json", PIN, "Model reads counts", "strip-profile.json"),
        (
            "meter-enrollment.json",
            METER_PIN,
            "Camera reports center",
            "meter-profile.json",
        ),
    ):
        path = DEST / filename
        spec = read(path)
        assert digest(path) == pin
        assert all(
            digest(Path(__file__).parent / f) == h
            for f, h in spec["controller_sha256"].items()
        )
        for field, name in spec["cases"].items():
            folder = ROOT / name
            local = read(folder / prof)
            profile(folder, field, prof)
            assert spec["reference_mechanics"] == local["reference_mechanics_sha256"]
            assert spec["model"] == local["checkpoint"]
            assert all(
                digest(FIELDS[field].folder / n) == h
                for n, h in spec["inputs"][field].items()
            )
            a = read(folder / "bearing-audit.json")
            v = read(folder / "visual-audit.json")
            live = read(folder / "result.json")
            assert a["outcome"] == v["outcome"] == live["answer"]["outcome"]
            assert a["inspection_passed"] == v["passed"] == live["passed"]
            assert (
                a["frames"] == v["frames"]
                and v["leased_operations"] == a["leased_operations"]
            )
            assert all(digest(folder / f) == h for f, h in a["source_sha256"].items())
            trace = live["trace"]
            for t in trace:
                assert receipt(t["reply"])["result_id"] == t["result_id"]
                assert t["reply"]["model"] == v["model"]
                assert datetime.fromisoformat(
                    t["reply"]["created_at"]
                ) > datetime.fromisoformat(spec["time"])
            assert (
                len({t["result_id"] for t in trace}) == a["model_calls"] == len(trace)
            )
            measured = [
                t["instrument_reading"]["reported"]
                for t in trace
                if "instrument_reading" in t
            ]
            rows.append(
                dict(
                    method=label,
                    case=name,
                    field=field,
                    model=v["model"],
                    outcome=v["outcome"],
                    passed=v["passed"],
                    reason=v["reason"],
                    xy_px=v["final_xy_error_px"],
                    focus_sections=v["final_z_error_sections"],
                    peak_dn=v["final_peak_dn"],
                    frames=v["frames"],
                    operations=v["leased_operations"],
                    calls=len(trace),
                    camera_measurements=measured,
                    final_frame=live["answer"]["frame_id"],
                    source_ceiling_dn=v["source_signal_ceiling_dn"],
                    sha256={
                        p.name: digest(p)
                        for p in sorted(folder.iterdir())
                        if p.is_file()
                    },
                )
            )
    assert len(rows) == 6
    errors = matched_frames()
    write_json(DEST / "results.json", dict(matched_error_px=errors, episodes=rows))
    return rows, errors


def review():
    rows, errors = summarize()
    with PdfPages(DEST / "readout-review.pdf") as pdf:
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.06,
            0.91,
            "When a strip reading changes a microscope decision",
            size=20,
            weight="bold",
        )
        fig.text(
            0.06,
            0.85,
            "Four archived FS−050 bursts and six fresh real-model inspections on the simulated four-axis pickup.",
            size=12,
        )
        table_ax = fig.add_axes([0.06, 0.43, 0.88, 0.33])
        table_ax.axis("off")
        cells = [
            [
                r["method"],
                r["field"].replace("zeiss-", "").upper(),
                r["outcome"].replace("_", " "),
                r["operations"],
                r["frames"],
                r["calls"],
            ]
            for r in rows
        ]
        tab = table_ax.table(
            cellText=cells,
            colLabels=[
                "Readout",
                "Field",
                "Outcome",
                "Leased moves",
                "Frames",
                "Model calls",
            ],
            cellLoc="left",
            colLoc="left",
            colWidths=[0.25, 0.12, 0.23, 0.15, 0.12, 0.13],
            bbox=[0, 0, 1, 1],
        )
        tab.auto_set_font_size(False)
        tab.set_fontsize(10)
        fig.text(
            0.06,
            0.33,
            f"On the four archived bursts the strip-based reading recovered all four positions. Largest error {max(errors):.2f} pixels.",
            size=11,
        )
        fig.text(
            0.06,
            0.26,
            "On fresh FS−050 frames the model chose Y strip I (946 counts). Strip E contained 22,679 counts. The arm held.",
            size=11,
        )
        fig.text(
            0.06,
            0.19,
            "On FW−040 the focus survey reached its limit without bracketing a peak. On FS−100 the edge feature remained unresolved.",
            size=11,
        )
        fig.text(
            0.06,
            0.10,
            "The separated cohorts include known development and control fields. Each row is one first attempt with that enrolled method.",
            size=10,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(
            0.06, 0.91, "What the camera and agent could verify", size=20, weight="bold"
        )
        fig.text(
            0.06,
            0.855,
            "Actual final shutter from each camera-measurement trial. Each image uses its own display range.",
            size=12,
        )
        for i, r in enumerate(rows[3:]):
            left = 0.06 + i * 0.31
            ax = fig.add_axes([left, 0.44, 0.25, 0.33])
            ax.imshow(
                np.asarray(
                    Image.open(
                        ROOT / r["case"] / "frames" / (r["final_frame"] + ".png")
                    )
                ),
                cmap="gray",
                interpolation="nearest",
            )
            ax.axis("off")
            ax.set_title(r["field"].upper().replace("ZEISS-", ""))
            fig.text(left, 0.39, r["outcome"].replace("_", " "), weight="bold", size=12)
            fig.text(left, 0.34, f"Peak {r['peak_dn']} DN", size=11)
            if r["passed"]:
                fig.text(
                    left,
                    0.29,
                    f"XY {r['xy_px']:.2f} px  /  focus {r['focus_sections']:.2f} sections",
                    size=10,
                )
        fig.text(
            0.06,
            0.18,
            "FS−050 reached 1,456 DN against a 2,200 DN brightness floor. Two gain settings and the source volume verified the exposure limit.",
            size=11,
        )
        fig.text(
            0.06,
            0.11,
            "The agent received the measured center and three shutter positions before selecting the next action. LLS7 finished inside the brightness window.",
            size=10,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    review()
