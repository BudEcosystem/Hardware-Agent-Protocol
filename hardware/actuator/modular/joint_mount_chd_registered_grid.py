"""Check native detector sampling when a registered focus plane predicts insufficient light."""

from statistics import median
import numpy as np

from bead_volume import CENTER, SCALE
from joint_mount_chd_detector_sampling import DetectorSampling
from joint_mount_chd_lateral import RegisteredXYInspection
from joint_mount_chd_tilt_bench import write_json
from rack_bead_focus import Inconclusive, MIN_PEAK_DN


class RegisteredGridInspection(RegisteredXYInspection, DetectorSampling):
    """Use the installed grid positioning and lamp feedback on the same capture stream."""

    def __init__(self, *args, wrist_limit, **kwargs):
        super().__init__(
            *args, wrist_limit=wrist_limit, wrist_command_limit=wrist_limit, **kwargs
        )
        self.grid_decisions = []

    async def focus(self, positions, stage):
        await super().focus(positions, stage)
        if stage != "refine":
            return
        initial = dict(self.dials)
        burst = next(
            c["result"] for c in reversed(self.op.calls) if c["name"] == "stream_frames"
        )
        projected = (max(f["peak_dn"] for f in burst) + 5) * 2 ** (
            (65 - initial["light"]) / 50
        )
        record = dict(
            initial=initial,
            frame=self.last["frame_id"],
            projected_ceiling_dn=projected,
            triggered=projected < MIN_PEAK_DN,
        )
        self.grid_decisions.append(record)
        if not record["triggered"]:
            return
        if len(self.grid_decisions) > 1:
            raise Inconclusive("native sampling already attempted for this task")
        self.sampling["initial"] = initial
        for i, key in enumerate(("stage_x", "stage_y")):
            await self.position(
                key, (round(SCALE[i] * initial[key] - 0.5) + 0.5) / SCALE[i]
            )
        middle = round(initial["focus"] * SCALE[2])
        scores = []
        for section in range(middle - 2, middle + 3):
            frames = await self.position("focus", section / SCALE[2])
            signal = median(f["peak_dn"] for f in frames)
            self.sampling["sections"].append(
                dict(
                    section=section,
                    median_peak_dn=signal,
                    frames=[f["frame_id"] for f in frames],
                )
            )
            if (
                min(f["peak_dn"] for f in frames) < 8
                or max(f["peak_dn"] for f in frames) >= 4090
                or any(
                    np.linalg.norm(np.array(f["bead_center_px"]) - CENTER) > 2.5
                    for f in frames
                )
            ):
                raise Inconclusive(
                    "native grid shutter is uncentered, dark or saturated"
                )
            scores.append(signal)
        idx = int(np.argmax(scores))
        if idx in (0, 4) or scores[idx] <= max(scores[idx - 1], scores[idx + 1]) + 5:
            raise Inconclusive("native grid lacks an interior intensity maximum")
        target = middle + idx - 2
        frames = await self.position("focus", target / SCALE[2])
        if median(f["peak_dn"] for f in frames) < scores[idx] - 5:
            raise Inconclusive("native grid maximum did not recover")
        self.sampling["winning_section"] = target
        self.sampling["return_frames"] = [f["frame_id"] for f in frames]

    async def inspect(self, model, trace, decision):
        try:
            return await super().inspect(model, trace, decision)
        finally:
            write_json(self.folder / "registered-grid.json", self.grid_decisions)
