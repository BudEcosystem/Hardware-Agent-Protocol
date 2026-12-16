"""Qualification and independent custody/position evidence for a parked dry-focus corridor."""

import math
import re
import secrets
import time

from triAct.loader.endpoint import SENSOR
from .focus_home import compact, idle, qualified_turret_detent

XY = ("AX03", "AX04")


def validate(profile, axes):
    corridor = profile["field_travel"]
    if not isinstance(corridor, dict) or "xy_window_pulses" in profile:
        raise ValueError("Choose a single XY reference for the dry focus profile")
    for name in ("stage_travel_sha256", "park_survey_sha256"):
        if not re.fullmatch("[0-9a-f]{64}", str(corridor.get(name))):
            raise ValueError("Register the fitted " + name)
    bounds = corridor.get("xy_window_mm")
    if (
        not isinstance(bounds, list)
        or len(bounds) != 2
        or any(
            not isinstance(w, list)
            or len(w) != 2
            or any(type(n) not in (int, float) or not math.isfinite(n) for n in w)
            or w[0] >= w[1]
            for w in bounds
        )
    ):
        raise ValueError(
            "Qualify both physical carriage intervals over the complete focus stroke"
        )
    park = corridor.get("park_axis_position")
    lo, hi = profile["focus_window_pulses"]
    if (
        type(park) is not int
        or lo <= park <= hi
        or any(axes[a].get("clutch_required") is not True for a in XY)
    ):
        raise ValueError(
            "Require a distinct dry travel park and both engaged stage clutch readers"
        )
    # Includes relative changes of the fixed and carriage marker planes with Z.
    for name in ("axial_projection_error_mm", "stationary_tolerance_mm"):
        val = corridor.get(name)
        if type(val) not in (int, float) or not math.isfinite(val) or val <= 0:
            raise ValueError("Measure the dry focus corridor " + name)


class FieldScope:
    def __init__(self, job, config):
        self.job, self.device, self.c = job, job.device, config
        self.park = config["park_axis_position"]
        self.limits = self.origin = self.latest = None
        self.receipts = []

    async def open(self):
        from .installed import reading

        d, c = self.device, self.c
        survey = d.conf.get("park_survey", {})
        if (
            not d.metrology
            or c["park_survey_sha256"] != survey.get("survey_sha256")
            or survey.get("expires_utc", 0) <= time.time()
            or d.conf.get("stage_travel_sha256") != c["stage_travel_sha256"]
        ):
            raise ValueError(
                "Physical focus corridor requires the enrolled carriage and current park survey"
            )
        for axis in XY:
            ident, client = d.ports[axis]
            reg = await reading(client, ident, "stage_travel_calibration")
            if (
                reg["digest"] != c["stage_travel_sha256"]
                or self.limits
                and reg != self.limits
            ):
                raise ValueError(
                    "The gateway travel qualification differs from the focus corridor"
                )
            self.limits = reg
        if any(
            not self.limits[a + "_min"] <= w[0] < w[1] <= self.limits[a + "_max"]
            for a, w in zip(("x", "y"), c["xy_window_mm"])
        ):
            raise ValueError("Focus corridor extends beyond surveyed XY travel")

    def spindle(self, state):
        if state["axis"] not in XY:
            idle(state)
            return compact(state)
        if (
            state.get("clutch_required") is not True
            or state.get("clutch_state") != "engaged"
            or type(state.get("clutch_epoch")) is not int
            or not 0 <= state["clutch_epoch"] < 0x7FFFFFFF
            or not state.get("gateway_epoch")
            or state["motor_permit"]
            or not 0 <= state["vm_mv"] < 1000
        ):
            raise ValueError(
                "Both stage drives must stay inhibited with their observed clutches engaged"
            )
        # A stale coordinate has no quantitative meaning, even when its value looks reasonable.
        pin = {
            k: state[k]
            for k in (
                "axis",
                "uid",
                "boot",
                "encoder_edges",
                "clutch_epoch",
                "gateway_epoch",
                "reference_valid",
            )
        }
        if state["reference_valid"]:
            pin["absolute_pulses"] = state["absolute_pulses"]
        return pin

    def fresh(self):
        if (
            self.latest is None
            or time.monotonic_ns() > self.latest["valid_until_monotonic_ns"]
            or self.device.conf["park_survey"]["expires_utc"] <= time.time()
        ):
            raise ValueError(
                "Independent carriage or park calibration expired before the focus action"
            )

    async def photograph(self, phase):
        result = await self.device.metrology.measure(self.job, None, reserved=True)
        reading = result["stage"]
        xy = [reading["x_mm"], reading["y_mm"]]
        radius = (
            reading["uncertainty_mm"]
            + self.limits["settled_drift"]
            + self.c["axial_projection_error_mm"]
        )
        if any(
            not w[0] + radius <= pt <= w[1] - radius
            for pt, w in zip(xy, self.c["xy_window_mm"])
        ):
            raise ValueError(
                "The photographed carriage uncertainty overlaps the dry focus clearance boundary"
            )
        origin = self.origin or {"xy_mm": xy, "radius_mm": radius}
        if (
            math.dist(origin["xy_mm"], xy) + origin["radius_mm"] + radius
            > self.c["stationary_tolerance_mm"]
        ):
            raise ValueError(
                "Carriage moved or its image cannot verify the qualified stationary tolerance"
            )
        if self.latest and (
            reading["sequence"] <= self.latest["sequence"]
            or reading["sample_sha256"] == self.latest["sample_sha256"]
        ):
            raise ValueError("Carriage photograph did not advance")
        receipt = dict(
            phase=phase,
            xy_mm=xy,
            radius_mm=radius,
            sequence=reading["sequence"],
            sample_sha256=reading["sample_sha256"],
            archive=result["archive"],
            valid_until_monotonic_ns=reading["started_monotonic_ns"]
            + 1_000_000 * self.limits["max_observation_age_ms"],
        )
        self.latest = receipt
        self.fresh()
        self.origin = self.origin or receipt
        self.receipts.append(receipt)
        return receipt

    async def contacts(self, pins, inventory, *, parked):
        d = self.device
        p = await d.observe_focus_park(
            secrets.token_hex(16), {a: pins[a] for a in ("AX01", "AX02")}
        )
        clear = bool(inventory["sensors"] & (1 << SENSOR.index("stage_safe")))
        if (
            p["survey_sha256"] != self.c["park_survey_sha256"]
            or p["in_band"] is not parked
            or clear is not parked
            or time.monotonic_ns() > p["valid_until_monotonic_ns"]
        ):
            raise ValueError(
                "Independent focus switch or loader travel-clearance contact disagrees with the registered position"
            )
        return dict(parked=parked, loader_stage_safe=clear, witness=p)


def has_field_travel(device):
    profiles = device.conf.get("camera_focus", [])
    if isinstance(profiles, dict):
        profiles = [profiles]
    return any("field_travel" in p for p in profiles)


async def require_field_travel_park(device):
    """Fresh independent Z park and loader clearance before XY on a corridor-equipped stand."""
    if not has_field_travel(device):
        return None
    device.check_homing_leases()
    survey = device.conf["park_survey"]
    pins = {}
    for axis in ("AX01", "AX02"):
        spindle = await device.axis_state(axis)
        idle(spindle)
        pins[axis] = compact(spindle)
    profiles = device.conf["camera_focus"]
    if not isinstance(profiles, list):
        profiles = [profiles]
    inventory = await device.inventory()
    turret = await qualified_turret_detent(device, await device.axis_state("AX05"))
    if not any(
        device.axes["AX05"]["settings"].get(str(p["dry_objective"])) == turret
        and (not inventory["stage"] or inventory["stage"] in p["slide_ids"])
        and p.get("field_travel", {}).get("park_survey_sha256")
        == survey["survey_sha256"]
        and pins["AX01"]["absolute_pulses"] == p["field_travel"]["park_axis_position"]
        and pins["AX02"]["absolute_pulses"] == p["coarse_axis_position"]
        for p in profiles
    ):
        raise ValueError("Return both focus axes to the registered stage-travel park")
    check = await device.observe_focus_park(secrets.token_hex(16), pins)
    if (
        check["survey_sha256"] != survey["survey_sha256"]
        or not check["in_band"]
        or time.monotonic_ns() > check["valid_until_monotonic_ns"]
        or not inventory["sensors"] & (1 << SENSOR.index("stage_safe"))
    ):
        raise ValueError(
            "The independent park switch and loader stage-travel clearance must both agree"
        )
    return check
