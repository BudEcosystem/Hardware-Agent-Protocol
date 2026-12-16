"""Compare joint condenser and iris settings on a registered high-contrast field."""

import asyncio
from copy import deepcopy

from triAct.camera.owner import advanced

from .camera_focus import CAMERA_FIELDS
from .focus_home import compact, digest
from .optical_quality import (
    measure_target_quality,
    summarize_target_quality,
    target_correlation,
)
from .stage_registration import stage_scope

AXES = ("AX07", "AX09")
SETTINGS = ("iris_settings", "condenser_settings")
LABELS = ("iris_setting", "condenser_setting")
STATIONARY = {"AX01", "AX02", "AX03", "AX04"}
BARREL_FIELDS = ("registration", "uid", "boot", "seat_epoch", "objective", "barrel_id")


def validate_profile(cfg, axes):
    if (
        not isinstance(cfg, dict)
        or not isinstance(cfg.get("qualification_id"), str)
        or not cfg["qualification_id"].strip()
    ):
        raise ValueError(
            "Supply the qualification for this fitted iris, condenser and target."
        )
    if set(axes) != {f"AX{i:02}" for i in range(1, 10)}:
        raise ValueError("Field tuning requires the complete nine-axis stand.")
    slides = cfg.get("slide_ids")
    if (
        not isinstance(slides, list)
        or not slides
        or any(not isinstance(s, str) or not s.strip() for s in slides)
        or len(set(slides)) != len(slides)
    ):
        raise ValueError("Register each qualified target slide once.")
    lens = cfg.get("dry_objective")
    if (
        type(lens) is not int
        or lens not in (4, 10, 20, 40)
        or str(lens) not in axes["AX05"].get("settings", {})
        or "camera" not in axes["AX08"].get("settings", {})
    ):
        raise ValueError("Register the dry objective and camera path for this field.")
    windows = cfg.get("stationary_windows")
    if (
        not isinstance(windows, dict)
        or set(windows) != STATIONARY
        or any(
            not isinstance(w, list)
            or len(w) != 2
            or any(type(n) is not int for n in w)
            or w[0] > w[1]
            for w in windows.values()
        )
    ):
        raise ValueError(
            "Qualify both focus and stage pulse intervals for the complete condenser sweep."
        )
    if type(cfg.get("settle_ms")) is not int or not 0 <= cfg["settle_ms"] <= 60000:
        raise ValueError("Supply the measured optical settling time in milliseconds.")
    grid = {}
    for axis, name in zip(AXES, SETTINGS):
        marks = cfg.get(name)
        available = axes[axis].get("settings", {})
        if (
            not isinstance(marks, list)
            or not 2 <= len(marks) <= 5
            or any(not isinstance(mark, str) or mark not in available for mark in marks)
            or len(set(marks)) != len(marks)
        ):
            raise ValueError(
                f"Choose two to five distinct commissioned {axis} settings."
            )
        positions = [available[mark] for mark in marks]
        if len(set(positions)) != len(positions):
            raise ValueError(f"Two {axis} settings occupy the same spindle position.")
        grid[axis] = dict(sorted(zip(positions, marks)))
    return grid


def profiles(config, axes):
    entries = config if isinstance(config, list) else [config]
    if not entries:
        raise ValueError(
            "Register at least one target and dry objective for field tuning."
        )
    result = [(cfg, validate_profile(cfg, axes)) for cfg in entries]
    if len({cfg["qualification_id"] for cfg, _ in result}) != len(result):
        raise ValueError(
            "Use a distinct qualification ID for each target and dry-objective profile."
        )
    return result


def matches_field(cfg, scope):
    return (
        scope["custody"]["stage"] in cfg["slide_ids"]
        and str(cfg["dry_objective"]) == scope["objective"]
        and all(
            low <= scope["spindles"][a]["absolute_pulses"] <= high
            for a, (low, high) in cfg["stationary_windows"].items()
        )
    )


def ranked_positions(positions):
    """Require distinguishable scores and independent comparisons along both axes."""
    valid = sorted(
        (p for p in positions if p["assessment"]["accepted"]),
        key=lambda p: p["assessment"]["score"],
        reverse=True,
    )
    if not valid:
        return None, "No setting produced repeatable target edges in two exposures."
    winner = valid[0]
    if not all(
        any(p[axis] != winner[axis] and p[other] == winner[other] for p in valid[1:])
        for axis, other in (LABELS, LABELS[::-1])
    ):
        return (
            None,
            "The usable exposures do not isolate a change on each control at the leading setting.",
        )
    lead = winner["assessment"]
    if any(
        lead["score"] - lead["uncertainty"]
        <= p["assessment"]["score"] + p["assessment"]["uncertainty"]
        for p in valid[1:]
    ):
        return (
            None,
            "The leading score overlaps the repeatability allowance of another setting.",
        )
    return winner, None


class FieldScan:
    def __init__(self, job, key, cfg, grid, scope):
        self.job = job
        self.prefix = digest(job.dir.name + ":" + key)
        self.cfg = cfg
        self.grid = grid
        self.expected = deepcopy(scope)
        self.barrel = self.current_barrel()
        self.camera = None
        self.last_stamp = None
        self.target_reference = None
        self.operation_ids = set()
        self.initial = tuple(scope["spindles"][a]["absolute_pulses"] for a in AXES)
        self.receipt = dict(
            status="inconclusive",
            qualification_id=cfg["qualification_id"],
            evidence=scope["evidence"],
            fingerprint=scope["fingerprint"],
            slide=scope["custody"]["stage"],
            objective=scope["objective"],
            barrel=self.barrel,
            initial=self.describe(self.initial),
            samples=[],
            positions=[],
            moves=[],
        )

    def current_barrel(self):
        report = self.job.state["objective_reader"]
        if report.get("status") != "seated":
            raise ValueError(
                "The objective needs a fresh independently seated barrel reading."
            )
        return {k: report[k] for k in BARREL_FIELDS}

    def describe(self, pair):
        return dict(
            iris_setting=self.grid["AX07"].get(pair[0]),
            condenser_setting=self.grid["AX09"].get(pair[1]),
            iris_pulses=pair[0],
            condenser_pulses=pair[1],
        )

    def check_initial(self):
        states = self.job.state["spindles"]
        for axis, start in zip(AXES, self.initial):
            low, high = min(self.grid[axis]), max(self.grid[axis])
            live = states[axis]
            if not live["lower"] <= low <= start <= high <= live["upper"]:
                raise ValueError(
                    f"The {axis} grid or starting pulse is outside the qualified travel."
                )
            if live["max_move"] <= 0:
                raise ValueError(
                    f"The {axis} drive has no commissioned move allowance."
                )

    async def check(self):
        await self.job.guard()
        if (
            self.current_barrel() != self.barrel
            or await stage_scope(self.job) != self.expected
        ):
            raise RuntimeError(
                "The optics, slide custody or a stationary spindle changed during field tuning."
            )

    async def go(self, pair):
        for axis, target in zip(AXES, pair):
            while self.expected["spindles"][axis]["absolute_pulses"] != target:
                await self.check()
                before = self.expected["spindles"][axis]
                delta = target - before["absolute_pulses"]
                limit = self.job.state["spindles"][axis]["max_move"]
                if limit <= 0:
                    raise ValueError(f"{axis} lost its per-move qualification.")
                dest = before["absolute_pulses"] + max(-limit, min(limit, delta))

                def check_spindle(state, _):
                    if compact(state) != before:
                        raise ValueError(
                            "Spindle changed immediately before the optical move."
                        )

                step = len(self.receipt["moves"])
                motion = await self.job.device.move(
                    axis,
                    target=dest,
                    key=f"opt-motion-{self.prefix}-{step}",
                    home_check=check_spindle,
                )
                # Record a completed physical effect even if the next observation fails.
                self.receipt["moves"].append(motion)
                self.job.event(
                    "move",
                    f"Set {axis} to {dest} pulses for the field comparison.",
                    axis=axis,
                    operation=motion,
                )
                await self.job.guard()
                after = compact(self.job.state["spindles"][axis])
                if after != dict(
                    before,
                    absolute_pulses=dest,
                    encoder_edges=motion["result"]["encoder_edges"],
                ):
                    raise RuntimeError(
                        f"{axis} settled position or controller identity disagrees with its receipt."
                    )
                self.expected["spindles"][axis] = after
                await self.check()

    async def sample(self, pair, phase):
        await self.check()
        index = len(self.receipt["samples"])
        frame = await self.job.capture(
            f"Measure reference edges at iris {pair[0]} and condenser {pair[1]} pulses.",
            key=f"opt-frame-{self.prefix}-{index}",
            stage_reference=True,
        )
        meta = frame["sensor"]
        signature = {k: meta[k] for k in CAMERA_FIELDS}
        stamp = (meta["sequence"], meta["device_timestamp_us"])
        barrier = (meta["barrier_sequence"], meta["barrier_device_timestamp_us"])
        if (
            frame["stage_reference"] != self.expected
            or self.current_barrel() != self.barrel
            or not meta["operation_id"]
            or meta["operation_id"] in self.operation_ids
            or not meta["stream_epoch"]
            or (self.camera is not None and signature != self.camera)
            or stamp == (None, None)
            or not advanced(self.last_stamp, barrier)
            or not advanced(barrier, stamp)
        ):
            raise RuntimeError(
                "The field, camera settings, optical seat or fresh exposure identity changed."
            )
        self.camera, self.last_stamp = signature, stamp
        self.operation_ids.add(meta["operation_id"])
        quality = await asyncio.to_thread(
            measure_target_quality, self.job.dir / frame["raw_frame"], meta
        )
        sample = dict(
            **self.describe(pair),
            phase=phase,
            quality={k: v for k, v in quality.items() if k != "target_fingerprint"},
            frame=frame["frame"],
            raw_frame=frame["raw_frame"],
            sha256=meta["sha256"],
            frame_id=meta["frame_id"],
            operation_id=meta["operation_id"],
        )
        self.receipt["samples"].append(sample)
        self.job.event(
            "observation",
            "Read target edges from the original camera exposure.",
            field_optics_sample=sample,
        )
        return quality

    async def assess(self, pair, phase):
        await self.go(pair)
        await asyncio.sleep(self.cfg["settle_ms"] / 1000)
        readings = [await self.sample(pair, phase) for _ in range(2)]
        assessment = summarize_target_quality(readings)
        if assessment["accepted"]:
            if self.target_reference is None:
                self.target_reference = readings[0]
            similarity = min(
                target_correlation(self.target_reference, r) for r in readings
            )
            assessment["minimum_field_correlation"] = similarity
            if similarity < 0.90:
                raise RuntimeError(
                    "The registered target structure changed between optical settings."
                )
        result = dict(
            **self.describe(pair),
            phase=phase,
            assessment=assessment,
            frames=[s["frame"] for s in self.receipt["samples"][-2:]],
        )
        self.job.event(
            "observation",
            "Compare repeated exposures at the settled settings.",
            field_optics_position=result,
        )
        return result

    async def run(self):
        self.check_initial()
        iris, condenser = [list(self.grid[a]) for a in AXES]
        if abs(iris[-1] - self.initial[0]) < abs(iris[0] - self.initial[0]):
            iris.reverse()
        if abs(condenser[-1] - self.initial[1]) < abs(condenser[0] - self.initial[1]):
            condenser.reverse()
        for i, x in enumerate(iris):
            for y in condenser if i % 2 == 0 else reversed(condenser):
                self.receipt["positions"].append(await self.assess((x, y), "sweep"))
        best, reason = ranked_positions(self.receipt["positions"])
        final = self.initial
        if best is not None:
            pair = (best["iris_pulses"], best["condenser_pulses"])
            # Approach again after taking both axes away, even if the scan finished at the winner.
            challenge = tuple(
                max(self.grid[a], key=lambda p: abs(p - b)) for a, b in zip(AXES, pair)
            )
            await self.go(challenge)
            check = await self.assess(pair, "confirmation")
            self.receipt["confirmation"] = check
            revised = [check if p is best else p for p in self.receipt["positions"]]
            winner, reason = ranked_positions(revised)
            original, observed = best["assessment"], check["assessment"]
            if (
                winner is check
                and abs(observed["score"] - original["score"])
                <= observed["uncertainty"] + original["uncertainty"]
            ):
                final = pair
                self.receipt.update(status="confirmed", selected=check)
            else:
                reason = (
                    reason
                    or "The independent return exposures did not reproduce the winning score."
                )
        if self.receipt["status"] != "confirmed":
            self.receipt["detail"] = reason
            self.receipt["restored"] = await self.assess(self.initial, "restoration")
        await self.check()
        self.receipt.update(final=self.describe(final), camera=self.camera)
        return self.receipt


async def tune_field(job, key):
    d = job.device
    options = profiles(d.conf.get("field_optics"), d.axes)
    async with d.held_homing_leases(include_camera=True):
        await job.guard()
        scope = await stage_scope(job)
        matching = [(cfg, grid) for cfg, grid in options if matches_field(cfg, scope)]
        if len(matching) != 1:
            raise ValueError(
                "Select a unique qualified target, dry objective, stage field and focus interval."
            )
        cfg, grid = matching[0]
        scan = FieldScan(job, key, cfg, grid, scope)
        try:
            return await scan.run()
        except BaseException as exc:
            job.event(
                "status",
                "Field comparison interrupted. Read the current pose before further motion.",
                field_optics_interruption=dict(
                    detail=str(exc),
                    initial=scan.receipt["initial"],
                    completed_moves=len(scan.receipt["moves"]),
                    exposures=len(scan.receipt["samples"]),
                ),
            )
            raise
