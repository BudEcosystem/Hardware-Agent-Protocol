"""Derive the net encoder endpoint state for a compound request following a fault."""

from datetime import datetime
from math import isfinite

ENCODER_COUNT_DEG = 360 / 65536


def endpoint_summary(before, after):
    record = dict(
        net_arm_endpoint="insufficient_evidence",
        maximum_joint_difference_deg=None,
        resolution_deg=ENCODER_COUNT_DEG,
    )
    try:
        if (
            not before
            or not after
            or not before["epoch"]
            or before["epoch"] != after["epoch"]
        ):
            return record
        if (
            before["quality"] != "valid"
            or after["quality"] != "valid"
            or after["sequence"] <= before["sequence"]
        ):
            return record
        timestamps = [datetime.fromisoformat(x["acquiredAt"]) for x in (before, after)]
        if any(t.tzinfo is None for t in timestamps) or timestamps[1] < timestamps[0]:
            return record
        a, b = before["value"], after["value"]
        if not all(
            len(v) == 4
            and all(
                isinstance(x, (float, int)) and not isinstance(x, bool) and isfinite(x)
                for x in v
            )
            for v in (a, b)
        ):
            return record
        change = max(abs(x - y) for x, y in zip(a, b, strict=True))
    except (KeyError, TypeError, ValueError, OverflowError):
        return record
    record.update(
        maximum_joint_difference_deg=change,
        net_arm_endpoint=(
            "different_endpoint" if change > ENCODER_COUNT_DEG else "same_endpoint"
        ),
    )
    return record


def terminal_state(readback):
    failed = readback["final_arm_operation"]
    moves = readback["phases"]
    if not moves or moves[-1] != failed or failed["state"] != "failed":
        raise ValueError(
            "expected a terminal failed operation within this knob request"
        )
    errors = readback.get("errors", {})
    return dict(
        knob=readback["knob"],
        failed_operation=failed["operation_id"],
        last_phase=failed["phase"],
        last_primitive_effect=failed["effect"],
        may_have_acted=failed["error"]["mayHaveActed"],
        completed_phases=[r["phase"] for r in moves if r["state"] == "completed"],
        **endpoint_summary(
            readback["before"], None if "after" in errors else readback["after"]
        ),
        readback_errors=errors,
        inspection_outcome="unresolved"
    )
