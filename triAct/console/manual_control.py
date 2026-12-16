"""Observe the clutch and output encoder without a motor command or a motion lease."""

import asyncio
import time


STATES = {"engaged", "released", "transition", "invalid", "unsupported"}
OBSERVABLE = ("clutch_state", "clutch_epoch", "encoder_edges", "motor_permit")


def valid_epoch(value):
    return type(value) is int and 0 <= value < 2**31


def checked_spindle(state, *, required):
    """Keep a missing or disengaged fitted pickup out of motion and pose references."""
    if not required and not state.get("clutch_required"):
        return state
    if (
        state.get("clutch_required") is not True
        or state.get("clutch_state") not in STATES
        or not valid_epoch(state.get("clutch_epoch"))
    ):
        return {
            **state,
            "reference_valid": False,
            "clutch_required": True,
            "clutch_state": "unsupported",
            "clutch_epoch": None,
        }
    if state["clutch_state"] != "engaged":
        return {**state, "reference_valid": False}
    return state


async def observe_handwheel(job, axis, duration_ms):
    """Sample fresh passive diagnostics, retaining every observed state transition."""
    from .installed import current_observation
    from .micrometer import JobCancelled

    device = job.device
    if axis not in device.ports:
        raise ValueError(f"{axis} is absent from this installation.")
    origin = await device.axis_state(axis)
    if not origin.get("clutch_required") or origin.get("clutch_state") == "unsupported":
        raise ValueError(f"{axis} has no registered operating clutch reader.")
    ident, client = device.ports[axis]
    start = time.monotonic()
    samples = []
    changed = []
    last = None
    while True:
        if job.cancel():
            raise JobCancelled("The passive handwheel observation was stopped.")
        obs = await current_observation(client, ident, "clutch_state")
        value = obs.value
        if (
            any(value.get(k) != origin[k] for k in ("axis", "uid", "boot"))
            or obs.evidence != origin["encoder_evidence"]
            or value.get("clutch_state") not in STATES - {"unsupported"}
            or not valid_epoch(value.get("clutch_epoch"))
            or type(value.get("encoder_edges")) is not int
            or type(value.get("motor_permit")) is not bool
            or type(value.get("vm_mv")) is not int
            or value["vm_mv"] < 0
            or obs.epoch != origin.get("gateway_epoch")
            or not obs.epoch
            or type(obs.sequence) is not int
            or value["clutch_epoch"] < origin["clutch_epoch"]
            or (
                last is not None
                and (
                    obs.epoch != last["gateway_epoch"]
                    or obs.sequence <= last["sequence"]
                    or value["clutch_epoch"] < last["clutch_epoch"]
                )
            )
        ):
            raise ValueError(
                "The clutch reader identity, observation order or signal changed unexpectedly."
            )
        now = time.monotonic()
        sample = {k: value[k] for k in (*OBSERVABLE, "vm_mv")}
        sample.update(
            elapsed_ms=round((now - start) * 1000),
            gateway_epoch=obs.epoch,
            sequence=obs.sequence,
            age_ms=obs.age_ms,
        )
        samples.append(sample)
        if last is None or any(sample[k] != last[k] for k in OBSERVABLE):
            changed.append(len(samples) - 1)
            job.event(
                "handwheel",
                f"{axis} clutch {sample['clutch_state']}, encoder {sample['encoder_edges']} edges.",
                pod_axis=axis,
                handwheel_sample=sample,
                state={},
            )
        last = sample
        left = duration_ms / 1000 - (now - start)
        if left <= 0:
            break
        await asyncio.sleep(min(0.075, left))
    final = await device.axis_state(axis)
    if (
        not final.get("clutch_required")
        or final.get("clutch_state") == "unsupported"
        or final.get("gateway_epoch") != origin.get("gateway_epoch")
        or final["clutch_epoch"] < last["clutch_epoch"]
    ):
        raise ValueError(
            "The final commissioned pickup or clutch event counter changed unexpectedly."
        )
    job.state = {"spindles": {axis: final}}

    # A hand can move between the last scheduled sample and the final spindle
    # read. Preserve both readings; the last sample never stands in for the latter.
    def endpoint(state):
        return {k: state[k] for k in (*OBSERVABLE, "reference_valid", "vm_mv")}

    return dict(
        axis=axis,
        uid=origin["uid"],
        boot=origin["boot"],
        evidence=origin["encoder_evidence"],
        requested_duration_ms=duration_ms,
        initial=endpoint(origin),
        final=endpoint(final),
        epoch_changed=origin["clutch_epoch"] != final["clutch_epoch"],
        samples=samples,
        changes=changed,
    )
