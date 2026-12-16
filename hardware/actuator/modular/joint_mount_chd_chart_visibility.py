"""Compare live axis readings with the bar heights actually visible to the model."""

from hashlib import sha256
from io import BytesIO

import numpy as np
from PIL import Image

from joint_mount_chd_axis_readout import LETTERS, chart
from joint_mount_chd_field_transfer import FOLDER, ROOT, read
from joint_mount_chd_field_identity import OUT
from joint_mount_chd_registered_spot import window
from joint_mount_chd_tilt_bench import write_json


def visible_bars(rendered):
    with Image.open(BytesIO(rendered)) as im:
        a = np.asarray(im.convert("RGB"))
    if a.shape != (300, 600, 3):
        raise ValueError("unexpected projection chart")
    bars = []
    for x in range(37, 600, 73):
        fill = (a[:227, x, :] == 245).all(axis=1)
        rows = np.flatnonzero(fill)
        if not len(rows) or rows[-1] != 226 or not fill[rows[0] :].all():
            raise ValueError("invalid projection bar")
        bars.append(len(rows))
    if len(bars) != 8:
        raise ValueError("expected eight bars")
    return bars


def observation(raw, row):
    view, profile = chart(raw, row["axis"])
    assert sha256(view).hexdigest() == row["chart_sha256"] and profile == row["profile"]
    heights = visible_bars(view)
    winner = [LETTERS[i] for i, n in enumerate(heights) if n == max(heights)]
    i = LETTERS.index(row["letter"])
    numeric = profile[i] == max(profile) and profile.count(max(profile)) == 1
    assert row["matches_unique_max"] == numeric
    return dict(
        decision_id=row["result_id"],
        axis=row["axis"],
        letter=row["letter"],
        profile=profile,
        rendered_heights=heights,
        visible_winners=winner,
        numeric_correct=numeric,
        chart_supports_reading=winner == [row["letter"]],
        chart_sha256=row["chart_sha256"],
    )


def review():
    from joint_mount_chd_identity_review import TRACK, TRANSFER

    records = []
    episodes = [e["name"] for e in read(FOLDER / "campaign.json")["episodes"]]
    for case in episodes:
        folder = ROOT / case
        for row in read(FOLDER / (case + ".json"))["rows"]:
            fid = row["frame_id"]
            raw = (folder / "frames" / (fid + ".png")).read_bytes()
            records.extend(
                dict(
                    case=case,
                    group="frozen-frame replay",
                    frame_id=fid,
                    **observation(raw, a)
                )
                for a in row["axis_readings"]
            )
    for case in [
        *episodes,
        "detector-sampling-liu-row-13",
        TRACK,
        "registered-focus-zeiss-fs000",
        TRANSFER,
    ]:
        folder = ROOT / case
        live = read(folder / "result.json")
        trace = live["trace"]
        for j, t in enumerate(trace):
            if "axis" not in t:
                continue
            fid = t["frame_id"]
            raw = (folder / "frames" / (fid + ".png")).read_bytes()
            if "tracking_anchor" in t:
                ref = t["tracking_anchor"]
                before = (folder / "frames" / (ref["frame_id"] + ".png")).read_bytes()
                raw, _ = window(
                    raw,
                    before,
                    ref["xy"],
                    ref["dials"],
                    live["transmission"]["exposure_dials"][fid],
                    calibrated_gain=t.get("calibrated_gain", False),
                )
            nxt = j + 2 - t["axis"]
            action = trace[nxt].get("action") if nxt < len(trace) else None
            records.append(
                dict(
                    case=case,
                    group="live inspection",
                    frame_id=fid,
                    next_action=action,
                    **observation(raw, t)
                )
            )
    assert len({r["decision_id"] for r in records}) == len(records)
    summary = {}
    for kind in ("frozen-frame replay", "live inspection"):
        s = [r for r in records if r["group"] == kind]
        summary[kind] = dict(
            total=len(s),
            numeric_correct=sum(r["numeric_correct"] for r in s),
            supported=sum(r["chart_supports_reading"] for r in s),
            visible_ties=sum(len(r["visible_winners"]) > 1 for r in s),
            numeric_correct_with_tie=sum(
                r["numeric_correct"] and len(r["visible_winners"]) > 1 for r in s
            ),
        )
    result = dict(summary=summary, records=records)
    write_json(OUT / "chart-visibility.json", result)
    print(summary)


if __name__ == "__main__":
    review()
