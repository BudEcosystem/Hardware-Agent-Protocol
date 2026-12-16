"""Blind live-model comparison of a ruler view and two separate six-pixel-bin intensity plots."""

import asyncio
import base64
from hashlib import sha256
from io import BytesIO
import json
import math
from itertools import groupby
from statistics import median

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from bead_volume import CENTER, FIELDS, SCALE
from joint_mount_chd_native_spot import refine
from joint_mount_chd_optical_window import DEST, MODEL, ROOT
from joint_mount_chd_tilt_bench import write_json
from joint_mount_chd_visual import local_locate, render
from rack_bead_focus import Inconclusive
from ollama_decision import chat, receipt

LETTERS = "ABCDEFGH"
PROMPT = "Which letter has the tallest white bar? Answer one letter A to H."
SCHEMA = {
    "type": "object",
    "properties": {"letter": {"type": "string", "enum": list(LETTERS)}},
    "required": ["letter"],
}


def chart(raw, axis):
    with Image.open(BytesIO(raw)) as im:
        pixels = np.asarray(im, dtype=float)
    if (
        pixels.shape != (48, 48)
        or pixels.min() < 0
        or pixels.max() > 4095
        or axis not in (0, 1)
    ):
        raise ValueError("invalid camera exposure or projection axis")
    signal = np.maximum(pixels - np.median(pixels), 0)
    profile = signal.sum(axis=axis).reshape(8, 6).sum(axis=1)
    im = Image.new("RGB", (600, 300), "#101010")
    draw = ImageDraw.Draw(im)
    font = ImageFont.truetype(
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34
    )
    for i, value in enumerate(profile):
        x = 10 + 73 * i
        h = round(204 * value / max(1, profile.max()))
        draw.rectangle((x, 225 - h, x + 55, 226), fill="#f5f5f5")
        draw.text((x + 27, 235), LETTERS[i], font=font, anchor="mt", fill="white")
    out = BytesIO()
    im.save(out, format="PNG")
    return out.getvalue(), profile.tolist()


async def read_axis(model, raw, axis):
    img, values = chart(raw, axis)
    response = await chat(
        dict(
            model=model,
            stream=False,
            messages=[
                dict(
                    role="user", content=PROMPT, images=[base64.b64encode(img).decode()]
                )
            ],
            format=SCHEMA,
            options=dict(temperature=0, seed=42, num_ctx=4096, num_predict=32),
        )
    )
    return reproduce_axis(response, axis, img, values)


def reproduce_axis(response, axis, image, values):
    data = json.loads(response["message"]["content"])
    letter = data["letter"]
    if not isinstance(letter, str) or len(letter) != 1 or letter not in LETTERS:
        raise ValueError("invalid intensity chart reading")
    idx = LETTERS.index(letter)
    return dict(
        **receipt(response),
        reply=response,
        axis=axis,
        letter=letter,
        bin_center=6 * idx + 2.5,
        matches_unique_max=values.count(max(values)) == 1
        and values[idx] == max(values),
        profile=values,
        chart_sha256=sha256(image).hexdigest()
    )


def fit_axes(raw, axes):
    if [a["axis"] for a in axes] != [0, 1]:
        raise ValueError("two ordered image axes required")
    coarse = dict(
        status="located" if all(a["matches_unique_max"] for a in axes) else "hold",
        x=axes[0]["bin_center"],
        y=axes[1]["bin_center"],
    )
    return coarse, refine(raw, coarse)


def eligible(reference, pose, signal):
    return (
        reference is not None
        and abs(reference["focus"] - pose["focus"]) <= 0.1
        and abs(reference["light"] - pose["light"]) <= 0.1
        and signal >= 0.94 * reference["signal_dn"]
    )


def replay_focus(result):
    """Recover each qualified return from the measured scan and commanded focus position."""
    from rack_bead_focus import axial_center, bracketed_focus

    calls = [c for c in result["calls"] if c["name"] in ("turn_knob", "stream_frames")]
    ends = {
        c["result"][-1]["frame_id"]: i
        for i, c in enumerate(calls)
        if c["name"] == "stream_frames"
    }
    anchors = {}
    for stage, rows in groupby(
        result["answer"]["focus_samples"], key=lambda r: r["stage"]
    ):
        samples = list(rows)
        if stage not in ("survey", "refine") or len(samples) < 7:
            continue
        pos = ends[samples[-1]["frame_ids"][-1]]
        if pos + 2 >= len(calls):
            continue
        command, capture = calls[pos + 1 : pos + 3]
        if command["name"] != "turn_knob" or capture["name"] != "stream_frames":
            continue
        scores = {}
        for sample in samples:
            burst = calls[ends[sample["frame_ids"][-1]]]["result"]
            assert sample["frame_ids"] == [f["frame_id"] for f in burst]
            score = median(f["spot_signal_dn"] for f in burst)
            assert score == sample["signal_dn"]
            scores[sample["dial_deg"]] = score
        x = sorted(scores)
        target = (
            bracketed_focus(scores)
            if stage == "survey"
            else axial_center(x, [scores[t] for t in x])["center_deg"]
        )
        if command["args"] != {"knob": "focus", "target_deg": round(target, 3)}:
            continue
        burst = capture["result"]
        fid = burst[-1]["frame_id"]
        signal = median(f["spot_signal_dn"] for f in burst)
        if signal >= 0.94 * max(scores.values()):
            pose = result["transmission"]["exposure_dials"][fid]
            anchors[fid] = dict(
                frame_id=fid, focus=pose["focus"], light=pose["light"], signal_dn=signal
            )
    previous = None
    eligible_frames = {}
    for c in calls:
        if c["name"] != "stream_frames":
            continue
        burst = c["result"]
        fid = burst[-1]["frame_id"]
        previous = anchors.get(fid, previous)
        if eligible(
            previous,
            result["transmission"]["exposure_dials"][fid],
            median(f["spot_signal_dn"] for f in burst),
        ):
            eligible_frames[fid] = previous
    return eligible_frames


async def confirm_position(inspection, model, raw, frame, trace):
    if not eligible(inspection.returned_focus, inspection.dials, inspection.score):
        raise Inconclusive("visual localizer held the field")
    axes = []
    for axis in (0, 1):
        await inspection.verify_pose("camera axis reading")
        try:
            reading = await read_axis(model, raw, axis)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            inspection.require_healthy()
            raise Inconclusive("unusable camera axis reading") from exc
        axes.append(reading)
        trace.append(
            dict(**reading, frame_id=frame["frame_id"], source_sha256=frame["sha256"])
        )
    await inspection.verify_pose("camera axis reading")
    _, (measurement, detail) = fit_axes(raw, axes)
    trace[-1].update(
        confirmed_measurement=measurement,
        confirmed_fit=detail,
        focus_reference=inspection.returned_focus,
    )
    if measurement["status"] != "located":
        raise Inconclusive("separate axis readings did not confirm the spot")
    return [measurement["x"], measurement["y"]]


async def evaluate(raw, truth):
    ruler = await local_locate(render(raw), MODEL, coarse=True)
    ruler_fit, detail = refine(raw, ruler["visual_measurement"])
    axes = [await read_axis(MODEL, raw, axis) for axis in (0, 1)]
    coarse, (axes_fit, more) = fit_axes(raw, axes)
    # Only a numeric disagreement with an otherwise isolated resolved spot can
    # enter a second reading. A model refusal or optical ambiguity is terminal.
    combined = (
        axes_fit
        if detail["reason"] == "model and native positions differ"
        else ruler_fit
    )

    def score(fit):
        if fit["status"] == "hold":
            return {"status": "hold"}
        err = None if truth is None else math.dist([fit["x"], fit["y"]], truth)
        return {
            "status": (
                "within 1.5 px" if err is not None and err <= 1.5 else "wrong location"
            ),
            "source_error_px": err,
        }

    return dict(
        ruler=ruler,
        axis_readings=axes,
        ruler_fit=detail,
        chart_fit=more,
        chart_coarse=coarse,
        scores={
            k: score(v)
            for k, v in (
                ("ruler", ruler_fit),
                ("charts", axes_fit),
                ("conditional", combined),
            )
        },
    )


async def benchmark():
    from joint_mount_chd_force_live import model_digest

    checkpoint = model_digest()
    rows = []
    # Include both endpoints, including the disputed final exposure in field 8.
    for case in ("selected", "liu-8", "liu-17"):
        folder = ROOT / ("optical-window-" + case)
        result = json.loads((folder / "result.json").read_bytes())
        field = FIELDS[result["transmission"]["field"]]
        origin = np.array(field.home[:2])
        ref = np.array(
            json.loads((field.folder / "source.json").read_bytes())[
                "reference_center_xyz"
            ][:2]
        )
        bursts = [c["result"] for c in result["calls"] if c["name"] == "stream_frames"]
        references = replay_focus(result)
        for i in np.unique(np.round(np.linspace(0, len(bursts) - 1, 8)).astype(int)):
            frame = bursts[i][-1]
            fid = frame["frame_id"]
            raw = (folder / "frames" / (fid + ".png")).read_bytes()
            assert sha256(raw).hexdigest() == frame["sha256"]
            pose = result["transmission"]["exposure_dials"][fid]
            truth = (
                CENTER + ref - origin - SCALE[:2] * [pose["stage_x"], pose["stage_y"]]
            ).tolist()
            rows.append(
                dict(
                    case=case,
                    frame_id=fid,
                    source_sha256=frame["sha256"],
                    truth_xy=truth,
                    focus_reference=references.get(fid),
                    **await evaluate(raw, truth)
                )
            )
    y, x = np.indices((48, 48))
    spot = 3000 * np.exp(-((x - 12) ** 2 + (y - 15) ** 2) / 6)
    for label, a in (
        ("blank", np.zeros_like(x)),
        ("single hot pixel", 4095 * ((x == 23) & (y == 22))),
        ("two equal spots", spot + np.roll(spot, (16, 18), (0, 1))),
    ):
        out = BytesIO()
        Image.fromarray(np.asarray(a, dtype=np.uint16)).save(out, format="PNG")
        raw = out.getvalue()
        rows.append(
            dict(
                case=label,
                source_sha256=sha256(raw).hexdigest(),
                truth_xy=None,
                **await evaluate(raw, None)
            )
        )
    assert model_digest() == checkpoint
    counts = {}
    identifiers = set()
    for row in rows:
        for t in (row["ruler"], *row["axis_readings"]):
            assert (
                receipt(t["reply"])["result_id"] == t["result_id"]
                and t["result_id"] not in identifiers
            )
            identifiers.add(t["result_id"])
        row["scores"]["focus-checked"] = row["scores"][
            "conditional" if row.get("focus_reference") else "ruler"
        ]
        for method, score in row["scores"].items():
            counts.setdefault(method, {}).setdefault(row["case"], []).append(
                score["status"]
            )
    write_json(
        DEST / "axis-readout.json",
        dict(checkpoint=checkpoint, calls=len(identifiers), summary=counts, rows=rows),
    )


async def disputed_readback():
    """Re-enter the confirmation on the archived disagreement without driving an arm."""
    from rack_bead_focus import Inspection
    from joint_mount_chd_visual import coarse_coordinates
    from joint_mount_chd_force_live import model_digest

    folder = ROOT / "optical-window-liu-8"
    result = json.loads((folder / "result.json").read_bytes())
    original = result["trace"][-1]
    fid = original["frame_id"]
    burst = next(
        c["result"]
        for c in result["calls"]
        if c["name"] == "stream_frames" and c["result"][-1]["frame_id"] == fid
    )
    frame = burst[-1]
    raw = (folder / "frames" / (fid + ".png")).read_bytes()
    assert frame["sha256"] == sha256(raw).hexdigest() == original["source_sha256"]
    assert receipt(original["reply"])["result_id"] == original["result_id"]
    _, fit = refine(raw, coarse_coordinates(original["reply"]["message"]["content"]))
    assert (
        fit == original["native_spot_fit"]
        and fit["reason"] == "model and native positions differ"
    )
    pose = result["transmission"]["exposure_dials"][fid]
    reference = replay_focus(result)[fid]
    checkpoint = model_digest()
    results = []
    for drift in (0, 0.5):
        reads = []

        class RecordedDials:
            fault = None

            async def call(self, tool):
                assert tool == "read_dials"
                now = dict(pose, stage_y=pose["stage_y"] + (drift if reads else 0))
                reads.append(now)
                return now

        inspection = Inspection(RecordedDials())
        inspection.dials = pose
        inspection.returned_focus = reference
        inspection.score = median(f["spot_signal_dn"] for f in burst)
        trace = []
        try:
            measured = await confirm_position(inspection, MODEL, raw, frame, trace)
            reason = "located"
        except Inconclusive as exc:
            measured, reason = None, str(exc)
        for t in trace:
            img, values = chart(raw, t["axis"])
            rebuilt = reproduce_axis(t["reply"], t["axis"], img, values)
            assert all(t[k] == v for k, v in rebuilt.items())
        if drift:
            assert (
                measured is None
                and reason == "stage_y dial changed during camera axis reading"
                and len(trace) == 1
            )
        results.append(
            dict(
                injected_stage_y_deg=drift,
                dial_reads=reads,
                measured_xy=measured,
                reason=reason,
                model_calls=len(trace),
                trace=trace,
            )
        )
    assert checkpoint == model_digest()
    write_json(
        DEST / "disputed-frame.json",
        dict(
            frame_id=fid,
            raw_sha256=frame["sha256"],
            original_result_id=original["result_id"],
            checkpoint=checkpoint,
            focus_reference=reference,
            outcomes=results,
        ),
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--disputed-frame",
        action="store_true",
        help="Replay the prior disagreement with settled and changed dial readbacks",
    )
    asyncio.run(
        disputed_readback() if parser.parse_args().disputed_frame else benchmark()
    )
