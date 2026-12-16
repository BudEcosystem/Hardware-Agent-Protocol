"""Repeat a missed axial return using a measured, ascending approach."""

import numpy as np

from joint_mount_chd_site_focus import SiteInspection
from joint_mount_chd_tilt_bench import write_json
from rack_bead_focus import Inconclusive


def approach(samples, commands, fitted, stage, limit):
    """Use the acquired rising flank to approach the best observed plane or fine fit."""
    if len(samples) != 7 or len(commands) != 7:
        return None
    pos = np.array([s["dial_deg"] for s in samples])
    signal = np.array([s["signal_dn"] for s in samples])
    if not np.all(np.isfinite([pos, signal, commands])) or not np.isfinite(fitted):
        return None
    peak = int(np.argmax(signal))
    if not 0 < peak < 6 or np.ptp(signal) < 8 or signal[peak] < 8:
        return None
    if min(np.diff(pos)) <= 0 or min(np.diff(commands)) <= 0:
        return None
    goal = float(pos[peak]) if stage == "survey" else fitted
    # The wider survey can land either side of a narrow peak. Use the actual
    # best plane for the coarse return and retain the fitted center in refinement.
    if not pos[0] < goal < pos[-1]:
        return None
    command = float(np.interp(goal, pos, commands))
    below = [v for v in commands if v <= command - 4]
    if not below or max(abs(command), abs(below[-1])) > limit:
        return None
    return dict(
        goal_deg=goal,
        below_deg=float(below[-1]),
        command_deg=round(command, 3),
        peak_dn=float(signal[peak]),
    )


class ReturnInspection(SiteInspection):
    def __init__(self, *args, wrist_limit, **kwargs):
        super().__init__(*args, **kwargs)
        self.limit = wrist_limit
        self.returns = []

    async def focus(self, positions, stage):
        start = len(self.samples)
        pose = dict(self.dials)
        commands = (
            list(positions)
            if stage == "survey"
            else [float(np.clip(pose["focus"], -36, 36)) + i for i in range(-24, 25, 8)]
        )
        try:
            return await super().focus(positions, stage)
        except Inconclusive as exc:
            if (
                str(exc) != "spot signal did not recover after returning to focus"
                or self.site is None
            ):
                raise
            self.require_healthy()
            target = (
                self.op.calls[-4]["args"]
                if self.op.calls[-4]["name"] == "turn_knob"
                else {}
            )
            if target.get("knob") != "focus":
                raise
            plan = approach(
                self.samples[start:], commands, target["target_deg"], stage, self.limit
            )
            if plan is None or abs(self.dials["focus"] - plan["goal_deg"]) < 0.1:
                raise

        record = dict(stage=stage, missed_frame=self.last["frame_id"], **plan)
        self.returns.append(record)
        self.stage = stage + "_return"
        try:
            for key, label in (
                ("below_deg", "approach_frame"),
                ("command_deg", "returned_frame"),
            ):
                await self.verify_pose("directional focus return")
                if any(
                    abs(self.dials[k] - pose[k]) > 0.1
                    for k in ("stage_x", "stage_y", "light")
                ):
                    raise Inconclusive(
                        "field or illumination changed during directional return"
                    )
                if key == "command_deg" and self.dials["focus"] > plan["goal_deg"] - 2:
                    raise Inconclusive("focus approach did not clear the target")
                await self.turn("focus", plan[key])
                record[label] = self.last["frame_id"]
            if any(
                abs(self.dials[k] - pose[k]) > 0.1
                for k in ("stage_x", "stage_y", "light")
            ):
                raise Inconclusive(
                    "field or illumination changed during directional return"
                )
            if abs(self.dials["focus"] - plan["goal_deg"]) > 0.1:
                raise Inconclusive("directional return missed the measured focus angle")
            if self.score < max(8, 0.94 * plan["peak_dn"]):
                raise Inconclusive(
                    "directional return did not recover the optical peak"
                )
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
            write_json(self.folder / "directional-returns.json", self.returns)
