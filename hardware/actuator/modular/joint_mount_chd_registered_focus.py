"""Measure axial response only on the spot associated with the previous stage observation."""

import argparse
import asyncio
from functools import partial
from hashlib import sha256
import math
from statistics import median
import json
import numpy as np
from rack_bead_focus import axial_center

from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_edge_probe import decoded, features
from joint_mount_chd_registered_spot import RegisteredSpot
from joint_mount_chd_tilt_bench import write_json
from rack_bead_focus import Inconclusive


def measure_plane(raw, anchor, pose):
    if any(
        abs(pose[k] - anchor["dials"][k]) > 0.1 for k in ("stage_x", "stage_y", "light")
    ):
        raise Inconclusive("stage or gain changed in tracked focus sweep")
    peaks = features(decoded(raw))
    local = [p for p in peaks if math.dist(p[:2], anchor["xy"]) <= 8]
    if not local or (len(local) > 1 and local[1][2] >= 0.65 * local[0][2]):
        raise Inconclusive("tracked plane has no isolated local maximum")
    x, y, signal = local[0]
    if min(x, y, 47 - x, 47 - y) < 5:
        raise Inconclusive("tracked plane is clipped")
    return dict(
        xy=[x, y], signal=signal, global_xy=peaks[0][:2], global_signal=peaks[0][2]
    )


class TrackedFocus(RegisteredSpot):
    calibrated_gain = True
    fallback_reasons = {"weak or ambiguous peak", "model and native positions differ"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.sweep = None
        self.sweeps = []

    async def focus(self, positions, stage):
        if stage != "refine":
            return await super().focus(positions, stage)
        if self.anchor is None:
            raise Inconclusive("no measured bead for focus refinement")
        self.sweep = dict(anchor=self.anchor[0], observations=[])
        self.sweeps.append(self.sweep)
        try:
            await super().focus(positions, stage)
        finally:
            self.sweep = None

    async def capture(self):
        burst = await super().capture()
        if self.sweep is None:
            return burst
        rows = []
        for frame in burst:
            fid = frame["frame_id"]
            raw = (self.folder / "frames" / (fid + ".png")).read_bytes()
            if sha256(raw).hexdigest() != frame["sha256"]:
                raise Inconclusive("tracked focus frame receipt mismatch")
            rows.append(
                dict(
                    frame_id=fid, **measure_plane(raw, self.sweep["anchor"], self.dials)
                )
            )
        if any(math.dist(row["xy"], rows[0]["xy"]) > 2 for row in rows):
            raise Inconclusive("tracked focus plane was not repeatable")
        self.score = median(row["signal"] for row in rows)
        self.sweep["observations"].append(
            dict(dials=dict(self.dials), rows=rows, score=self.score)
        )
        return burst

    async def inspect(self, model, trace, decision):
        try:
            return await super().inspect(model, trace, decision)
        finally:
            write_json(self.folder / "tracked-focus.json", self.sweeps)


def replay_sweeps(folder, result):
    from joint_mount_chd_axis_readout import replay_focus
    from joint_mount_chd_layout import digest

    # The focus replay accepts the measured on-target score of each raw shutter
    # in place of the full-field maximum for captures made in this mode only.
    calls = [
        dict(c) for c in result["calls"] if c["name"] in ("turn_knob", "stream_frames")
    ]
    shots = result["transmission"]["exposure_dials"]
    index = {
        c["result"][-1]["frame_id"]: i
        for i, c in enumerate(calls)
        if c["name"] == "stream_frames"
    }
    sweeps = json.loads((folder / "tracked-focus.json").read_bytes())
    decisions = [t for t in result["trace"] if t.get("action") == "refine_focus"]
    samples = [s for s in result["answer"]["focus_samples"] if s["stage"] == "refine"]
    n = 0
    for sweep, decision in zip(sweeps, decisions, strict=True):
        anchor = sweep["anchor"]
        context = json.loads(decision["prompt"][decision["prompt"].index("{") :])
        assert (
            anchor["frame_id"] == context["frame_id"]
            and anchor["xy"] == context["center"]
        )
        assert anchor["dials"] == shots[anchor["frame_id"]] == context["dials"]
        origin = float(np.clip(anchor["dials"]["focus"], -36, 36))
        observations = sweep["observations"]
        assert len(observations) == 8
        expected = [origin + i for i in range(-24, 25, 8)]
        positions = []
        scores = []
        previous = index[anchor["frame_id"]]
        for j, obs in enumerate(observations):
            ids = [row["frame_id"] for row in obs["rows"]]
            i = index[ids[-1]]
            assert i == previous + 2
            previous = i
            burst = calls[i]["result"]
            assert [f["frame_id"] for f in burst] == ids and obs["dials"] == shots[
                ids[-1]
            ]
            cmd = calls[i - 1]["args"]
            if j == 7:
                expected.append(axial_center(positions, scores)["center_deg"])
            assert cmd == dict(knob="focus", target_deg=round(expected[j], 3))
            revised = []
            for row, f in zip(obs["rows"], burst, strict=True):
                path = folder / "frames" / (row["frame_id"] + ".png")
                assert (
                    digest(path) == f["sha256"]
                    and shots[row["frame_id"]] == obs["dials"]
                )
                assert row == dict(
                    frame_id=f["frame_id"],
                    **measure_plane(path.read_bytes(), anchor, obs["dials"])
                )
                revised.append(dict(f, spot_signal_dn=row["signal"]))
            calls[i]["result"] = revised
            score = median(f["spot_signal_dn"] for f in revised)
            assert score == obs["score"]
            if j == 7:
                assert score >= 0.94 * max(scores)
            else:
                positions.append(obs["dials"]["focus"])
                scores.append(score)
                assert samples[n] == dict(
                    stage="refine",
                    dial_deg=positions[-1],
                    signal_dn=score,
                    frame_ids=ids,
                )
                n += 1
    assert n == len(samples)
    return replay_focus(dict(result, calls=calls))


async def run(field, name):
    folder, profile = await selected_inspection(
        field,
        name,
        lambda _: partial(TrackedFocus, confirm_axes=True),
        reference_field="zeiss-fs000" if field == "zeiss-fs050" else field,
    )
    write_json(folder / "tracking-profile.json", profile)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("field", choices=["zeiss-fs000", "zeiss-fs100", "zeiss-fs050"])
    cli.add_argument("name")
    a = cli.parse_args()
    if not a.name or not all(c.isalnum() or c in "-_" for c in a.name):
        cli.error("invalid episode name")
    asyncio.run(run(a.field, a.name))
