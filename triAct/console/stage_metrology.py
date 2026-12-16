"""Observe the actual stage carriage and a selected motor with both stage drives off."""

import asyncio
from contextlib import AsyncExitStack, nullcontext
import math

from triAct.stage_datum.observation import (
    DIGEST as DIGEST,
    JPEG as JPEG,
    XY,
    configuration as configuration,
    read_archive as read_archive,
    unpack as unpack,
    retain_stage_archive,
    StageReaders,
)


class StageMetrology(StageReaders):
    async def measure(self, job, axis, *, reserved=False):
        d = job.device
        stage_ref = self.cfg["stage"]
        rotor_ref = self.cfg["rotors"].get(axis)
        if axis is not None and rotor_ref is None:
            raise ValueError(f"No independent rotor head enrolled for {axis}.")

        async def spindles():
            result = {}
            for a, s in zip(
                XY, await asyncio.gather(*(d.axis_state(a) for a in XY)), strict=True
            ):
                if s["motor_permit"] or not 0 <= s["vm_mv"] < 1000:
                    raise ValueError(
                        "Stage metrology requires both motor supplies inhibited."
                    )
                keys = [
                    "axis",
                    "uid",
                    "boot",
                    "encoder_edges",
                    "reference_valid",
                    "motor_permit",
                    "vm_mv",
                ]
                if s.get("clutch_required"):
                    if s["clutch_state"] not in ("engaged", "released"):
                        raise ValueError(
                            "A fitted stage clutch is between detents or unreadable."
                        )
                    keys += [
                        "clutch_epoch",
                        "clutch_state",
                        "gateway_epoch",
                        "gateway_sequence",
                    ]
                result[a] = {k: s[k] for k in keys}
            return result

        async def rotor(stack):
            w = await self.sample(
                stack, rotor_ref, "rotor-phase", "observe_rotor_phase"
            )
            if w.get("axis") != axis or w.get("pod_uid") != d.axes[axis]["uid"]:
                raise ValueError(
                    "Rotor observations came from a different stage drive."
                )
            if (
                type(w.get("phase_index")) is not int
                or not 0 <= w["phase_index"] < 32
                or type(w.get("mechanical_bin")) is not int
                or not 0 <= w["mechanical_bin"] < 160
            ):
                raise ValueError(
                    "The motor angle does not uniquely determine its electrical phase."
                )
            return w

        if reserved:
            d.check_homing_leases()
        async with (
            nullcontext() if reserved else d.held_motion_leases(),
            AsyncExitStack() as stack,
        ):
            before = await spindles()
            first = await rotor(stack) if axis else None
            stage = await self.sample(stack, stage_ref, "stage-datum", "measure")
            if (
                not all(
                    type(stage.get(k)) in (int, float) and math.isfinite(stage[k])
                    for k in ("x_mm", "y_mm", "uncertainty_mm")
                )
                or stage["uncertainty_mm"] <= 0
            ):
                raise ValueError("Invalid absolute stage measurement or uncertainty.")
            last = await rotor(stack) if axis else None
            after = await spindles()
            d.check_homing_leases()
            for a in XY:
                if any(
                    before[a][k] != after[a].get(k)
                    for k in before[a]
                    if k not in ("vm_mv", "gateway_sequence")
                ):
                    raise ValueError(f"{a} changed during stage metrology.")
                if (
                    "gateway_epoch" in before[a]
                    and after[a]["gateway_sequence"] <= before[a]["gateway_sequence"]
                ):
                    raise ValueError("Stage spindle readback did not advance.")
            if axis and any(
                first[k] != last[k] for k in ("mechanical_bin", "phase_index")
            ):
                raise ValueError(
                    "The measured rotor changed during the carriage photographs."
                )
        archive = await asyncio.to_thread(
            retain_stage_archive, job.dir, stage_ref["samples"], stage
        )
        return dict(
            status="measured",
            axis=axis,
            x_mm=stage["x_mm"],
            y_mm=stage["y_mm"],
            uncertainty_mm=stage["uncertainty_mm"],
            phase_index=last["phase_index"] if last else None,
            stage=stage,
            rotor_samples=[first, last] if first else [],
            spindles_before=before,
            spindles_after=after,
            archive=archive,
        )
