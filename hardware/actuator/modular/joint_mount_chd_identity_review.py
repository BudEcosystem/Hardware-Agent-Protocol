"""Audit the Zeiss field-identity diagnostics against enrolled specimens and motion receipts."""

import json
from itertools import product
import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np

from bead_volume import BeadCamera, CENTER, SCALE, FIELDS
from joint_mount_chd_bearing_audit import ROOT, audit as bearing_audit
from joint_mount_chd_edge_probe import decoded, features, edge_direction, overlap
from joint_mount_chd_field_identity import OUT
from joint_mount_chd_field_transfer import enrollment, read
from joint_mount_chd_layout import digest
from joint_mount_chd_optics_review import camera_video
from joint_mount_chd_reversal_audit import check
from joint_mount_chd_tilt_bench import write_json
from rack_bead_focus import replay

EDGE = "edge-probe-zeiss-fs100"
TRACK = "registered-spot-zeiss-fs000"
TRANSFER = "registered-focus-zeiss-fs050-first"
TRANSFER_SHA = "0c32527ca16345d889294de65d130f6ba4c7d215063eec1294025d95577c4886"


def profile(folder, field, filename):
    cfg = read(folder / filename)
    assert cfg["field"] == field
    old = (
        ROOT
        / ("field-transfer-" + cfg.get("reference_field", field) + "-axes")
        / "mechanics.json"
    )
    if folder.name == TRANSFER:
        from pathlib import Path

        path = OUT / "transfer-enrollment.json"
        p = read(path)
        assert (
            digest(path) == TRANSFER_SHA
            and p["field"] == field
            and p["episode"] == folder.name
        )
        assert (
            p["reference_mechanics"] == digest(old) and p["model"] == cfg["checkpoint"]
        )
        assert digest(FIELDS[field].folder / "source.json") == p["source"]
        assert digest(FIELDS[field].folder / "volume.npz") == p["volume"]
        assert all(
            digest(Path(__file__).parent / name) == h
            for name, h in p["controllers"].items()
        )
    assert cfg["reference_mechanics_sha256"] == digest(old)
    assert cfg["checkpoint"] == enrollment()["checkpoint"] and cfg[
        "result_sha256"
    ] == digest(folder / "result.json")
    reference = read(old)
    mechanics = read(folder / "mechanics.json")
    for key in ("focus_local_process_force_n", "focus_guide_compliance_yz_mm_n"):
        assert mechanics[key] == reference[key]
    assert (
        mechanics["bearing_gravity"]["stiffness_nm_rad"]
        == reference["bearing_gravity"]["stiffness_nm_rad"]
    )
    assert all(c["admitted"] for c in mechanics["contacts"])


def inspect_edge():
    folder = ROOT / EDGE
    field = "zeiss-fs100"
    r = read(folder / "result.json")
    profile(folder, field, "edge-profile.json")
    check(EDGE, root=ROOT, fixed_route=False)
    assert (
        r["installation_evidence"]["admitted"] and r["transmission"]["field"] == field
    )
    assert replay(folder, r) == read(folder / "replay.json")
    p = read(folder / "edge-probe.json")
    fids = r["transmission"]["exposure_dials"]
    frames = {
        f["frame_id"]: f
        for c in r["calls"]
        if c["name"] == "stream_frames"
        for f in c["result"]
    }

    def sensor(fid):
        path = folder / "frames" / (fid + ".png")
        assert digest(path) == frames[fid]["sha256"]
        return decoded(path.read_bytes())

    start = p["start"]
    fid = p["start_frames"][-1]
    assert fids[fid] == start and fid == p["frame_id"]
    axis = p["axis"]
    direction = edge_direction(features(sensor(fid)))
    assert direction and all(
        edge_direction(features(sensor(f))) == direction for f in p["start_frames"]
    )
    assert (
        axis == direction[0]
        and p["probe_target_deg"] == start[axis] + direction[1] * 40
    )
    choice = next(t for t in r["trace"] if t["result_id"] == p["decision_id"])
    assert choice["action"] == "inspect_edge" and choice["choices"] == [
        "inspect_edge",
        "hold",
    ]
    payload = json.loads(choice["prompt"][choice["prompt"].index("{") :])
    assert payload == {
        k: p[k]
        for k in ("axis", "start", "probe_target_deg", "start_frames", "frame_id")
    }
    assert not r["passed"] and r["answer"]["outcome"] == "unresolved" and not r["fault"]
    calls = r["calls"]
    order = [
        i
        for i, c in enumerate(calls)
        if c["name"] == "turn_knob" and c["args"]["knob"] in ("stage_x", "stage_y")
    ]
    assert order == [m["call"] for m in p["moves"]] and 2 <= len(order) <= 4
    target = p["probe_target_deg"]
    for j, m in enumerate(p["moves"]):
        i = m["call"]
        assert calls[i - 1]["name"] == "read_dials" and calls[i - 1]["result"] == (
            start if j == 0 else p["moves"][j - 1]["dials"]
        )
        assert (
            calls[i]["args"] == dict(knob=axis, target_deg=round(target, 3))
            and "error" not in calls[i]["result"]
        )
        assert m["command"] == round(target, 3)
        burst = next(
            c["result"] for c in calls[i + 1 :] if c["name"] == "stream_frames"
        )
        assert m["frames"] == [f["frame_id"] for f in burst]
        dial = fids[m["frames"][-1]]
        assert m["dials"] == dial and all(
            abs(dial[k] - v) <= 0.1 for k, v in start.items() if k != axis
        )
        target = start[axis] if j == 0 else target + start[axis] - dial[axis]
    assert (
        abs(dial[axis] - start[axis]) <= 0.15
        and p["restored"]
        and dial == r["final_dials"]
    )
    a = sensor(fid)
    initial = features(a)[0][:2]
    far, back = p["moves"][0], p["moves"][-1]
    revealed = features(sensor(far["frames"][-1]))
    assert revealed == p["revealed_peaks"]
    trial = {}
    meta = read(BeadCamera(field=field).spec.folder / "source.json")
    for label, m in (("away", far), ("returned", back)):
        b = sensor(m["frames"][-1])
        dx, dy = [
            SCALE[i] * (m["dials"][k] - start[k])
            for i, k in enumerate(("stage_x", "stage_y"))
        ]
        direct = overlap(a, b, [dx, dy])
        assert direct == p["overlap" if label == "away" else "return_overlap"]
        # Estimate the signed image translation from pixels alone, over the full
        # two-dimensional ±12 px search and an independent fractional refinement.
        options = [
            (overlap(a, b, [x, y]), x, y) for x, y in product(range(-12, 13), repeat=2)
        ]
        _, x0, y0 = max(row for row in options if row[0] is not None)
        candidates = [
            (overlap(a, b, [x0 + x, y0 + y]), x0 + x, y0 + y)
            for x, y in product(np.arange(-0.75, 0.751, 0.125), repeat=2)
        ]
        score, x, y = max(row for row in candidates if row[0] is not None)
        peaks = features(b)
        truth = (
            CENTER
            + np.array(meta["reference_center_xyz"][:2])
            - np.array(BeadCamera(field=field).spec.home[:2])
            - SCALE[:2] * [m["dials"]["stage_x"], m["dials"]["stage_y"]]
        )
        trial[label] = dict(
            frame_id=m["frames"][-1],
            dial_shift_px=[dx, dy],
            pixel_shift_px=[x, y],
            agreement_px=math.hypot(x - dx, y - dy),
            correlation=direct,
            strongest_xy=peaks[0][:2],
            label_xy=truth.tolist(),
            strongest_to_label_px=math.dist(peaks[0][:2], truth),
        )
    return dict(
        episode=EDGE,
        field=field,
        model_calls=len(r["trace"]),
        arm_moves=len(r["arm_moves"]),
        camera_frames=len(fids),
        initial_frame=fid,
        initial_peak_xy=initial,
        requested_axis=axis,
        final_return_error_deg=dial[axis] - start[axis],
        diagnostic_moves=len(order),
        reason=r["answer"]["reason"],
        measurements=trial,
    )


def tracking(case=TRACK, field="zeiss-fs000"):
    folder = ROOT / case
    profile(folder, field, "tracking-profile.json")
    bearing_audit(case, expected_field=field)
    r = read(folder / "result.json")
    from joint_mount_chd_visual_audit import audit

    audit(case, root=ROOT)
    s = read(folder / "visual-audit.json")
    meta = read(FIELDS[field].folder / "source.json")
    locations = []
    for m in s["visual_observations"]:
        if "model_xy" not in m:
            continue
        pose = r["transmission"]["exposure_dials"][m["frame_id"]]
        projected = (
            CENTER
            + np.array(meta["reference_center_xyz"][:2])
            - np.array(FIELDS[field].home[:2])
            - SCALE[:2] * [pose["stage_x"], pose["stage_y"]]
        )
        locations.append(
            dict(
                frame_id=m["frame_id"],
                truth_xy=projected.tolist(),
                used_xy=m["model_xy"],
                error_px=math.dist(projected, m["model_xy"]),
                tracking=m.get("tracking"),
            )
        )
    return dict(
        episode=case,
        field=field,
        model_calls=len(r["trace"]),
        arm_moves=s["leased_operations"],
        camera_frames=s["frames"],
        outcome=s["outcome"],
        passed=s["passed"],
        reason=s["reason"],
        final_peak_dn=s["final_peak_dn"],
        final_xy_error_px=s["final_xy_error_px"],
        final_z_error_sections=s["final_z_error_sections"],
        source_signal_ceiling_dn=s["source_signal_ceiling_dn"],
        locations=locations,
    )


def compare_focus():
    from statistics import median
    from joint_mount_chd_registered_focus import measure_plane
    from rack_bead_focus import axial_center

    folder = ROOT / TRACK
    result = read(folder / "result.json")
    last = next(t for t in result["trace"] if t.get("action") == "refine_focus")
    obs = json.loads(last["prompt"][last["prompt"].index("{") :])
    anchor = dict(frame_id=obs["frame_id"], dials=obs["dials"], xy=obs["center"])
    rows = []
    for sample in result["answer"]["focus_samples"]:
        if sample["stage"] != "refine":
            continue
        exposures = []
        for f in sample["frame_ids"]:
            a = measure_plane(
                (folder / "frames" / (f + ".png")).read_bytes(),
                anchor,
                result["transmission"]["exposure_dials"][f],
            )
            exposures.append(a)
        rows.append(
            dict(
                focus_deg=sample["dial_deg"],
                frame_ids=sample["frame_ids"],
                instrument=sample["signal_dn"],
                whole_field=median(e["global_signal"] for e in exposures),
                target=median(e["signal"] for e in exposures),
                whole_field_xy=exposures[-1]["global_xy"],
                target_xy=exposures[-1]["xy"],
            )
        )
    fitted = {
        k: axial_center([r["focus_deg"] for r in rows], [r[k] for r in rows])[
            "center_deg"
        ]
        for k in ("instrument", "whole_field", "target")
    }
    return dict(rows=rows, fitted_focus_deg=fitted, original=TRACK)


def draw_review(edge, track, comparison, corrected, transfer):
    envelope = read(OUT / "source-envelope.json")[0]

    def page(title, sub):
        fig = plt.figure(figsize=(11.7, 8.3))
        fig.text(0.06, 0.93, title, fontsize=21, weight="bold", color="#193e46")
        fig.text(0.06, 0.875, sub, fontsize=11)
        return fig

    def shot(fig, index, folder, fid, title, mark=None, truth=None):
        ax = fig.add_axes([0.06 + index * 0.316, 0.48, 0.255, 0.30])
        a = decoded((ROOT / folder / "frames" / (fid + ".png")).read_bytes())
        ax.imshow(
            a, cmap="gray", vmin=np.median(a), vmax=a.max(), interpolation="nearest"
        )
        if mark is not None:
            ax.scatter(
                *mark,
                s=105,
                marker="s",
                edgecolors="#ffb000",
                facecolors="none",
                linewidth=1.4,
            )
        if truth is not None:
            ax.scatter(*truth, s=85, marker="+", c="#39dbe1", linewidth=1.3)
        ax.set(xlim=(-0.5, 47.5), ylim=(47.5, -0.5))
        ax.axis("off")
        ax.set_title(title, fontsize=12)

    with PdfPages(OUT / "field-identity.pdf") as pdf:
        fig = page(
            "FS−100: which feature entered the frame?",
            "Reversible stage excursion at fixed focus and illumination. Real Qwen2.5-VL 3B on the simulated four-joint pickup.",
        )
        away, back = [edge["measurements"][a] for a in ("away", "returned")]
        shot(
            fig,
            0,
            EDGE,
            edge["initial_frame"],
            "Initial clipped feature",
            edge["initial_peak_xy"],
        )
        shot(
            fig,
            1,
            EDGE,
            away["frame_id"],
            "After measured Y excursion",
            away["strongest_xy"],
            away["label_xy"],
        )
        shot(
            fig,
            2,
            EDGE,
            back["frame_id"],
            "Restored initial dial",
            back["strongest_xy"],
            back["label_xy"],
        )
        fig.text(
            0.06,
            0.41,
            "Amber square marks the strongest feature. Cyan cross marks the projected specimen label during offline scoring.",
            fontsize=10,
        )
        fig.text(
            0.06,
            0.33,
            f'{away["strongest_to_label_px"]:.2f} px between the revealed peak and the assigned bead',
            fontsize=16,
            weight="bold",
        )
        fig.text(
            0.06,
            0.265,
            f'The signed dial displacement was {away["dial_shift_px"][1]:.2f} px. Image registration agreed within {away["agreement_px"]:.2f} px.',
            fontsize=11,
        )
        fig.text(
            0.06,
            0.19,
            f'Across all {len(envelope["cells"])} interpolation cells covering the pose tolerance, an outside peak exceeded all center candidates',
            fontsize=11,
        )
        fig.text(
            0.06,
            0.15,
            f'by at least {envelope["min_source_gap"]:.1f} raw source counts. The smallest centroid radius on 256 noisy poses was {envelope["min_observed_centroid_radius_px"]:.2f} px.',
            fontsize=11,
        )
        fig.text(
            0.06,
            0.07,
            "Images have independent display contrast. The live inspection held with specimen identity unresolved.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = page(
            "FS000: following the bead through stage motion",
            "A previously isolated spot anchors the next camera measurement. Model readings use the registered eight-pixel-radius region.",
        )
        loc = track["locations"]
        registered = [m for m in loc if m["tracking"]]
        for i, m in enumerate([loc[0], registered[0], loc[-1]]):
            shot(
                fig,
                i,
                TRACK,
                m["frame_id"],
                [
                    "Initial isolated spot",
                    "Registered after stage motion",
                    "Last accepted observation",
                ][i],
                m["used_xy"],
                m["truth_xy"],
            )
        fig.text(
            0.06,
            0.41,
            "Amber square marks the accepted center. Cyan cross marks the projected specimen label.",
            fontsize=10,
        )
        fig.text(
            0.06,
            0.33,
            f'{len(registered)} registered observations, {track["arm_moves"]} leased moves, {track["camera_frames"]} camera frames',
            fontsize=16,
            weight="bold",
        )
        fit = registered[0]["tracking"]
        fig.text(
            0.06,
            0.26,
            f'The first patch matched at correlation {fit["patch_correlation"]:.3f}, with {fit["residual_px"]:.3f} px displacement residual.',
            fontsize=11,
        )
        fig.text(
            0.06,
            0.20,
            f'Final source pose errors were {track["final_xy_error_px"]:.3f} px laterally and {track["final_z_error_sections"]:.3f} axial sections.',
            fontsize=11,
        )
        fig.text(
            0.06,
            0.135,
            f'Inspection outcome: {track["outcome"]}. {track["reason"]}.',
            fontsize=11,
        )
        fig.text(
            0.06,
            0.07,
            "These are development trials on previously inspected fields. Pixel errors describe the simulated optical measurement.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)

        fig = page(
            "FS000: measuring focus on the same bead",
            "Matched comparison on seven archived focus positions. Both plotted curves use the same Gaussian smoothing kernel.",
        )
        rows = comparison["rows"]
        ax = fig.add_axes([0.09, 0.24, 0.45, 0.48])
        for k, label in (
            ("whole_field", "Strongest feature anywhere"),
            ("target", "Previously observed bead"),
        ):
            ax.plot(
                [r["focus_deg"] for r in rows], [r[k] for r in rows], "o-", label=label
            )
        ax.set(
            xlabel="Measured focus dial (degrees)",
            ylabel="Signal above background (DN)",
        )
        ax.legend(fontsize=9)
        fig.text(0.6, 0.69, "Fitted focus on identical frames", size=13, weight="bold")
        for y, k, label in (
            (0.61, "whole_field", "Whole field"),
            (0.55, "target", "Tracked bead"),
        ):
            fig.text(
                0.6, y, f'{label}   {comparison["fitted_focus_deg"][k]:.2f}°', size=13
            )
        if corrected:
            fig.text(0.60, 0.42, "Separate live acquisition", size=13, weight="bold")
            fig.text(
                0.60,
                0.36,
                f'{corrected["arm_moves"]} moves and {corrected["camera_frames"]} frames',
                size=12,
            )
            fig.text(
                0.60,
                0.30,
                f'{corrected["final_xy_error_px"]:.3f} px lateral error',
                size=12,
            )
            fig.text(
                0.60,
                0.24,
                f'{corrected["final_z_error_sections"]:.3f} sections axial error',
                size=12,
            )
            fig.text(
                0.06,
                0.10,
                f'Live outcome: {corrected["outcome"]}. {corrected["reason"]}.',
                size=10,
            )
        pdf.savefig(fig)
        plt.close(fig)

        fig = page(
            "FS−050: first transfer of the revised routine",
            "A separate recorded acquisition, with controller and fixture hashes fixed before the first HMS command.",
        )
        episode = ROOT / TRANSFER
        r = read(episode / "result.json")
        c = [b for b in r["calls"] if b["name"] == "stream_frames"]
        for i, j in enumerate((0, len(c) // 2, -1)):
            fid = c[j]["result"][-1]["frame_id"]
            shot(
                fig,
                i,
                TRANSFER,
                fid,
                ["Initial exposure", "Middle observation", "Final exposure"][i],
            )
        fig.text(
            0.06,
            0.36,
            f'{transfer["arm_moves"]} leased moves, {transfer["camera_frames"]} frames and {transfer["model_calls"]} model calls',
            fontsize=16,
            weight="bold",
        )
        fig.text(
            0.06,
            0.28,
            f'Final pose errors were {transfer["final_xy_error_px"]:.3f} image pixels and {transfer["final_z_error_sections"]:.3f} axial sections.',
            fontsize=12,
        )
        fig.text(
            0.06,
            0.20,
            f'Outcome: {transfer["outcome"]}. {transfer["reason"]}.',
            fontsize=11,
        )
        fig.text(
            0.06,
            0.08,
            "All exposures use display contrast from their own sensor range. Acceptance uses the unscaled sensor data and source position.",
            fontsize=9,
        )
        from joint_mount_chd_chart_visibility import observation

        final_axes = r["trace"][-2:]
        pixels = (
            episode / "frames" / (final_axes[-1]["frame_id"] + ".png")
        ).read_bytes()
        x, y = [observation(pixels, t) for t in final_axes]
        assert len(x["visible_winners"]) == 2 and not y["chart_supports_reading"]
        letter = y["letter"]
        readable = " and ".join(x["visible_winners"])
        fig.text(
            0.06,
            0.145,
            f'Final X bars {readable} rendered at equal height. On Y the model chose {letter} ({y["rendered_heights"][ord(letter)-65]} pixels) over {y["visible_winners"][0]} ({max(y["rendered_heights"])} pixels).',
            fontsize=10,
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    edge = inspect_edge()
    track = tracking()
    comparison = compare_focus()
    corrected = tracking("registered-focus-zeiss-fs000")
    transfer = tracking(TRANSFER, "zeiss-fs050")
    hashes = {}
    for case in (EDGE, TRACK, corrected["episode"], TRANSFER):
        f = ROOT / case
        camera_video(f)
        hashes[case] = {
            p.name: digest(p)
            for p in sorted(f.iterdir())
            if p.is_file() and p.suffix in (".json", ".mp4")
        }
    write_json(OUT / "edge-audit.json", edge)
    write_json(OUT / "tracked-focus-audit.json", corrected)
    write_json(
        OUT / "live-results.json",
        dict(
            edge=edge,
            tracking=track,
            focus_comparison=comparison,
            corrected=corrected,
            transfer=transfer,
            source_sha256=hashes,
        ),
    )
    draw_review(edge, track, comparison, corrected, transfer)
