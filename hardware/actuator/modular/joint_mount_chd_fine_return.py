"""Require downstream angle and optical recovery at the fitted fine focus."""

import numpy as np

from joint_mount_chd_focus_return import ReturnInspection, approach
from joint_mount_chd_tilt_bench import write_json
from rack_bead_focus import Inconclusive


class FineReturnInspection(ReturnInspection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fine_returns = []

    async def focus(self, positions, stage):
        initial = dict(self.dials)
        start = len(self.samples)
        await super().focus(positions, stage)
        if stage != "refine":
            return
        fitted = self.fit["center_deg"]
        if abs(self.dials["focus"] - fitted) <= 0.1:
            return
        center = float(np.clip(initial["focus"], -36, 36))
        commands = [center + i for i in range(-24, 25, 8)]
        plan = approach(self.samples[start:], commands, fitted, "refine", self.limit)
        if plan is None:
            raise Inconclusive("fine angle lacks an ascending calibration bracket")
        record = dict(**plan, previous_frame=self.last["frame_id"])
        self.fine_returns.append(record)
        self.stage = "fine_closure"
        try:
            for cmd, key in (
                (plan["below_deg"], "approach_frame"),
                (plan["command_deg"], "returned_frame"),
            ):
                await self.verify_pose("fine focus closure")
                if key == "returned_frame" and self.dials["focus"] > fitted - 2:
                    raise Inconclusive("fine focus approach did not clear target")
                await self.turn("focus", cmd)
                record[key] = self.last["frame_id"]
                if any(
                    abs(initial[k] - self.dials[k]) > 0.1
                    for k in ("stage_x", "stage_y", "light")
                ):
                    raise Inconclusive(
                        "field or illumination changed during fine closure"
                    )
            if abs(self.dials["focus"] - fitted) > 0.1:
                raise Inconclusive("fine focus dial did not reach fitted center")
            if self.score < max(8, 0.94 * plan["peak_dn"]):
                raise Inconclusive("fine focus shutter missed required return signal")
            self.returned_focus = dict(
                frame_id=self.last["frame_id"],
                focus=self.dials["focus"],
                light=self.dials["light"],
                signal_dn=self.score,
            )
        finally:
            self.stage = None

    async def inspect(self, model, trace, decision):
        try:
            return await super().inspect(model, trace, decision)
        finally:
            write_json(self.folder / "fine-position.json", self.fine_returns)
