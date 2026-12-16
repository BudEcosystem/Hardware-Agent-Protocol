"""Reconcile an executed microscope turn whose optical acknowledgement failed."""

import asyncio
from datetime import datetime
import json
from math import isfinite

from joint_mount_chd_refusal_state import endpoint_summary

AXES = ("focus", "stage_x", "stage_y", "light")
DIAL_WINDOW_DEG = 0.05


async def dial_observation(operator):
    optical = operator.optical
    data = await optical.rpc(
        "bhms_read",
        device_id=optical.devices["spindles"],
        property="dial_positions",
        fresh=True,
    )
    return data["observation"]


def dial_values(row):
    if not row or row["quality"] != "valid" or not row["epoch"]:
        raise ValueError("invalid dial observation")
    values = json.loads(row["value"])
    if (
        not isinstance(values, dict)
        or set(values) != set(AXES)
        or not all(type(v) in (float, int) and isfinite(v) for v in values.values())
    ):
        raise ValueError("invalid dial positions")
    return values


def compare_dials(before, samples):
    result = dict(
        status="insufficient_evidence",
        delta_deg=None,
        continued_motion_observed=None,
        window_deg=DIAL_WINDOW_DEG,
    )
    if not samples:
        return result
    try:
        observations = [before, *samples]
        positions = [dial_values(row) for row in observations]
        times = [datetime.fromisoformat(row["acquiredAt"]) for row in observations]
        if any(t.tzinfo is None for t in times) or any(
            a["epoch"] != b["epoch"] or b["sequence"] <= a["sequence"] or end < start
            for a, b, start, end in zip(observations, samples, times, times[1:])
        ):
            return result
    except (KeyError, TypeError, ValueError, OverflowError):
        return result
    delta = {k: positions[-1][k] - positions[0][k] for k in AXES}
    result.update(
        status=(
            "changed"
            if max(map(abs, delta.values())) > DIAL_WINDOW_DEG
            else "within_window"
        ),
        delta_deg=delta,
        continued_motion_observed=(
            any(
                max(row[k] for row in positions[1:])
                - min(row[k] for row in positions[1:])
                > DIAL_WINDOW_DEG
                for k in AXES
            )
            if len(samples) > 1
            else None
        ),
    )
    return result


async def completed_readback(inspection, report, before_dials, optical_start):
    from joint_mount_chd_refusal_readback import validate_readback
    from joint_mount_chd_tilt_bench import write_json

    op = inspection.op
    optical = op.optical
    report.update(original_fault=op.fault, before_dials=before_dials, dial_samples=[])

    async def collect(key, call):
        try:
            return await call()
        except Exception as exc:
            report["errors"][key] = str(exc) or type(exc).__name__
            return None

    # Start at fault delivery. A running passive transmission can still move
    # while the camera action has already returned its terminal failure.
    sample = lambda: dial_observation(op)
    report["dial_samples"].append(await collect("dial_0", sample))
    report["after"] = await collect("after", op.joints)
    report["frames"] = await collect(
        "frames", lambda: op.call("stream_frames", count=3)
    )
    for i in range(1, 9):
        await asyncio.sleep(0.25)
        report["dial_samples"].append(await collect(f"dial_{i}", sample))
    try:
        report["dials"] = dial_values(report["dial_samples"][-1])
    except (KeyError, ValueError, TypeError):
        report["dials"] = None
    validate_readback(report, inspection.last, inspection.folder)
    if "frames" not in report["errors"]:
        inspection.last = report["frames"][-1]
    report["optical_actions"] = [
        row for row in optical.calls[optical_start:] if row["name"] == "stream_frames"
    ]
    state = dict(
        inspection_outcome="unresolved",
        last_arm_operation=report["final_arm_operation"],
        **endpoint_summary(report["before"], report["after"]),
        dials=compare_dials(before_dials, report["dial_samples"]),
        standstill="unconfirmed",
        last_verified_frame=inspection.last["frame_id"] if inspection.last else None,
        original_fault=op.fault,
    )
    if state["dials"]["status"] == "insufficient_evidence":
        report["errors"].setdefault(
            "dial_series", "missing or unordered dial observations"
        )
    report["readback_complete"] = not report["errors"]
    write_json(inspection.folder / "executed-turn-readback.json", report)
    write_json(inspection.folder / "executed-turn-state.json", state)
