"""Replay the two-axis meter, image eligibility, responses and specimen coordinates."""

import asyncio
from hashlib import sha256
import json
import math
from pathlib import Path

import numpy as np
from bead_volume import CENTER, FIELDS, SCALE
from joint_mount_chd_field_identity import OUT
from joint_mount_chd_field_transfer import ROOT, read
from joint_mount_chd_force_live import MODEL
from joint_mount_chd_identity_review import TRANSFER
from joint_mount_chd_layout import digest
from joint_mount_chd_registered_spot import window
from joint_mount_chd_strip_meter import assess, consult, prompt, strips
from joint_mount_chd_tilt_bench import write_json
from ollama_decision import receipt

DEST = OUT / "strip-readout"
PIN = "6f61b1e67100660caff2166caed399e36f7ed918529ef99d8e5aae76b8f6f20b"


def enrollment():
    path = DEST / "enrollment.json"
    data = read(path)
    assert digest(path) == PIN
    assert all(
        digest(Path(__file__).parent / n) == h
        for n, h in data["controller_sha256"].items()
    )
    for field, files in data["inputs"].items():
        assert all(digest(FIELDS[field].folder / n) == h for n, h in files.items())
    return data


def burst_for(folder, live, fid):
    burst = next(
        c["result"]
        for c in live["calls"]
        if c["name"] == "stream_frames" and c["result"][-1]["frame_id"] == fid
    )
    assert len(burst) == 3 and len({f["seq"] for f in burst}) == 3
    assert all(b["seq"] == a["seq"] + 1 for a, b in zip(burst, burst[1:]))
    dials = live["transmission"]["exposure_dials"]
    assert all(dials[f["frame_id"]] == dials[fid] for f in burst)
    paths = [folder / "frames" / (f["frame_id"] + ".png") for f in burst]
    assert all(digest(p) == f["sha256"] for p, f in zip(paths, burst, strict=True))
    return burst, [p.read_bytes() for p in paths]


def verified_views(folder, live, primary, row, previous, references):
    fid = primary["frame_id"]
    burst, views = burst_for(folder, live, fid)
    assert [f["frame_id"] for f in burst] == row["frame_ids"]
    reason = primary["native_spot_fit"]["reason"]
    assert primary["visual_measurement"]["status"] == "hold"
    if "focus_reference" in row:
        assert (
            reason == "model and native positions differ"
            and references[fid] == row["focus_reference"]
        )
    else:
        assert reason in ("weak or ambiguous peak", "model and native positions differ")
        anchor = row["tracking_anchor"]
        dials = live["transmission"]["exposure_dials"]
        assert (
            anchor["frame_id"] == previous["frame_id"]
            and anchor["xy"] == previous["model_xy"]
            and anchor["dials"] == dials[anchor["frame_id"]]
        )
        _, older = burst_for(folder, live, anchor["frame_id"])
        views = [
            window(
                v,
                older[-1],
                anchor["xy"],
                anchor["dials"],
                dials[fid],
                calibrated_gain=True,
            )[0]
            for v in views
        ]
    return views


def verify_instrument(folder, live, primary, previous, references, next_action):
    from joint_mount_chd_measured_position import measure

    row = primary["instrument_reading"]
    views = verified_views(folder, live, primary, row, previous, references)
    measured = measure(views)
    assert all(row[k] == v for k, v in measured.items())
    report = dict(
        frame_id=primary["frame_id"],
        source="three stationary sensor exposures",
        center_px=measured["xy"],
        minimum_strip_margin=[round(m["gap"], 4) for m in measured["meter"]],
        shutter_centers_px=[s["centroid_xy"] for s in measured["checks"]["shutters"]],
        visual_ruler_status=primary["native_spot_fit"]["reason"],
    )
    observation = json.loads(next_action["prompt"][next_action["prompt"].index("{") :])
    assert (
        row["reported"] == report == observation["camera_measurement"]
        and observation["center"] == measured["xy"]
    )
    assert report["frame_id"] == observation["frame_id"]
    return dict(status="located", x=measured["xy"][0], y=measured["xy"][1])


def verify_strip(folder, live, primary, row, previous, references):
    assert (
        row["frame_id"] == primary["frame_id"]
        and row["source_sha256"] == primary["source_sha256"]
    )
    views = verified_views(folder, live, primary, row, previous, references)
    meter = strips(views)
    answer = json.loads(row["reply"]["message"]["content"])
    assert (
        row["reply"]["model"] == live["model"]
        and receipt(row["reply"])["result_id"] == row["result_id"]
    )
    assert (
        row["meter"] == meter
        and row["prompt"] == prompt(meter)
        and row["strip_reading"] == answer
    )
    measurement, detail = assess(views, meter, answer)
    assert (
        row["confirmed_measurement"] == measurement and row["confirmed_fit"] == detail
    )
    return measurement


async def matched():
    enrollment()
    folder = ROOT / TRANSFER
    live = read(folder / "result.json")
    source = FIELDS["zeiss-fs050"]
    coords = read(source.folder / "source.json")["reference_center_xyz"][:2]
    cases = []
    for j, t in enumerate(live["trace"]):
        if t.get("axis") != 0:
            continue
        fid = t["frame_id"]
        burst, views = burst_for(folder, live, fid)
        meter = strips(views)
        reply = await consult(MODEL, meter)
        fit, detail = assess(views, meter, reply["strip_reading"])
        d = live["transmission"]["exposure_dials"][fid]
        truth = (
            CENTER
            + np.array(coords)
            - np.array(source.home[:2])
            - SCALE[:2] * [d["stage_x"], d["stage_y"]]
        )
        cases.append(
            dict(
                frame_id=fid,
                frames=[f["sha256"] for f in burst],
                legacy=[x["result_id"] for x in live["trace"][j : j + 2]],
                legacy_outcome=live["trace"][j + 1]["confirmed_measurement"],
                meter=meter,
                response=reply,
                measurement=fit,
                detail=detail,
                source_xy=truth.tolist(),
                error_px=(
                    math.dist([fit["x"], fit["y"]], truth)
                    if fit["status"] == "located"
                    else None
                ),
            )
        )
    assert len(cases) == 4
    write_json(DEST / "matched.json", cases)


if __name__ == "__main__":
    asyncio.run(matched())
