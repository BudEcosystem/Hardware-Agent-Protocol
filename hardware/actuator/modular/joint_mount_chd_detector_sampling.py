"""Acquire the native detector peak with measured dial positions on the selected arm."""

import argparse
import asyncio
import json
import math
from statistics import median

import numpy as np
from bead_volume import CENTER, SCALE
from joint_mount_chd_bearing_audit import ROOT
from joint_mount_chd_force_live import MODEL, model_digest
from joint_mount_chd_layout import digest
from joint_mount_chd_tilt_bench import write_json
from joint_mount_chd_trial import exercise
from joint_mount_chd_visual import ImageInspection
from rack_bead_focus import Inconclusive


class DetectorSampling(ImageInspection):
    """The registered camera grid is fixed to its home dial datum on this fixture."""

    def __init__(self, *args, wrist_command_limit, **kwargs):
        super().__init__(*args, **kwargs)
        self.limit = wrist_command_limit
        self.positive_bias = {}
        self.sampling = {
            "adjustments": [],
            "sections": [],
            "command_limit_deg": self.limit,
        }
        self.trace = None

    async def inspect(self, model, trace, decision):
        self.trace = trace
        try:
            return await super().inspect(model, trace, decision)
        finally:
            write_json(self.folder / "detector-sampling.json", self.sampling)

    async def measurement_turn(self, key, requested, purpose):
        await self.verify_pose("native detector sampling")
        if abs(requested) > self.limit:
            raise Inconclusive("detector sample outside registered wrist travel")
        start = len(self.op.calls)
        before = dict(self.dials)
        frame = self.last["frame_id"]
        burst = await super().turn(key, requested)
        calls = [
            j
            for j in range(start, len(self.op.calls))
            if self.op.calls[j]["name"] == "turn_knob"
        ]
        if len(calls) != 1:
            raise Inconclusive("missing detector sampling command receipt")
        self.sampling["adjustments"].append(
            dict(
                purpose=purpose,
                action_id=self.trace[-1]["result_id"],
                call=calls[0],
                axis=key,
                requested_deg=round(requested, 3),
                before=before,
                after=dict(self.dials),
                frame_before=frame,
                frames=[f["frame_id"] for f in burst],
            )
        )
        if any(abs(before[k] - v) > 0.10 for k, v in self.dials.items() if k != key):
            raise Inconclusive("another dial moved during native detector sampling")
        return burst

    async def position(self, key, target):
        # Re-approach from below after an overshoot so a backlash reversal does not
        # invalidate the last measured difference between wrist and downstream dial.
        burst = None
        for _ in range(3):
            if abs(target - self.dials[key]) <= 0.018 and burst is not None:
                return burst
            cmd = target + self.positive_bias.get(key, 0)
            if self.dials[key] >= target - 0.15:
                await self.measurement_turn(key, target - 5, "positive flank approach")
            burst = await self.measurement_turn(key, cmd, "grid readback")
            self.positive_bias[key] = round(cmd, 3) - self.dials[key]
            if abs(target - self.dials[key]) <= 0.018:
                return burst
        raise Inconclusive("native detector sample missed its downstream dial position")

    async def focus(self, positions, stage):
        await super().focus(positions, stage)
        if stage != "refine":
            return
        origin = dict(self.dials)
        self.sampling["initial"] = origin
        for i, key in enumerate(("stage_x", "stage_y")):
            phase = (round(SCALE[i] * origin[key] - 0.5) + 0.5) / SCALE[i]
            await self.position(key, phase)
        middle = round(origin["focus"] * SCALE[2])
        strengths = []
        for section in range(middle - 2, middle + 3):
            burst = await self.position("focus", section / SCALE[2])
            strength = median(f["peak_dn"] for f in burst)
            center = burst[-1]["bead_center_px"]
            if math.dist(center, (CENTER, CENTER)) > 2.5 or strength >= 4090:
                raise Inconclusive("uncentered or saturated native focus sample")
            strengths.append(strength)
            self.sampling["sections"].append(
                dict(
                    section=section,
                    median_peak_dn=strength,
                    frames=[f["frame_id"] for f in burst],
                )
            )
        i = int(np.argmax(strengths))
        if i in (0, 4) or strengths[i] <= max(strengths[i - 1], strengths[i + 1]) + 5:
            raise Inconclusive("native detector peak lacks a distinct interior section")
        burst = await self.position("focus", (middle + i - 2) / SCALE[2])
        if median(f["peak_dn"] for f in burst) < strengths[i] - 5:
            raise Inconclusive("native detector peak did not recover")
        self.sampling["winning_section"] = middle + i - 2
        self.sampling["return_frames"] = [f["frame_id"] for f in burst]

    async def turn(self, key, v):
        if key != "light" or not self.sampling.get("return_frames"):
            return await super().turn(key, v)
        # Limit the requested load-side wrist position; compensate lamp-dial lag
        # only after a measured move on the same flank.
        before = self.dials[key]
        if v > before:
            cmd = min(self.limit, v + self.positive_bias.get(key, 0))
        else:
            cmd = max(-self.limit, v)
        burst = await self.measurement_turn(key, cmd, "illumination adjustment")
        if self.dials[key] > before:
            self.positive_bias[key] = round(cmd, 3) - self.dials[key]
        return burst


async def selected_inspection(field, name, build_inspection, *, reference_field=None):

    # Match the witnessed actuator, spring tensors, force, guide and play from the
    # previous episode. No source target coordinates enter the inspection agent.
    reference_field = reference_field or field
    prev = ROOT / ("field-transfer-" + reference_field + "-axes") / "mechanics.json"
    m = json.loads(prev.read_bytes())
    width = m["reversal"]["full_width_arcmin"]
    guard = 65 - width / 60 - 2 * (360 / 65536)
    before = model_digest()
    folder = ROOT / name
    await exercise(
        13000,
        folder,
        MODEL,
        signed=True,
        home_registration=True,
        reversal_arcmin=width,
        home_flank=(1, 1, 1, 1),
        takeup_arcmin=2,
        paired_feedback=True,
        visual_center=True,
        local_focus=True,
        field=field,
        bearing_gravity=np.array(m["bearing_gravity"]["stiffness_nm_rad"]),
        focus_guide_compliance=m["focus_guide_compliance_yz_mm_n"],
        focus_force_n=m["focus_local_process_force_n"],
        focus_guide_force_ceiling=20,
        provider="ollama",
        refine_visual_spot=True,
        stage_prompt=True,
        image_inspection_type=build_inspection(guard),
    )
    assert before == model_digest()
    return folder, dict(
        field=field,
        checkpoint=before,
        reference_field=reference_field,
        reference_mechanics_sha256=digest(prev),
        result_sha256=digest(folder / "result.json"),
    )


async def run(field, name):
    from functools import partial

    folder, profile = await selected_inspection(
        field,
        name,
        lambda guard: partial(
            DetectorSampling, wrist_command_limit=guard, confirm_axes=True
        ),
    )
    write_json(
        folder / "sampling-profile.json",
        dict(
            **profile,
            sampling_sha256=digest(folder / "detector-sampling.json"),
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("field", choices=("liu-row-13", "zeiss-fs000", "zeiss-fs100"))
    parser.add_argument("name")
    a = parser.parse_args()
    if not a.name or not all(c.isalnum() or c in "-_" for c in a.name):
        parser.error("invalid episode directory")
    asyncio.run(run(a.field, a.name))
