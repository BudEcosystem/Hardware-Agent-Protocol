"""External MCP client for locating persistent dark marks on textured reference glass."""

import argparse
import asyncio
import hashlib
import json
import math
import sys

from triAct.camera.owner import advanced
from .camera_focus import timestamp
from .focus_home import idle
from .gauge_experiment import call
from .gauge_measurement import match_glass
from .spot_vision import (
    FieldQuality,
    UnresolvedProbe,
    classify,
    features,
    matches,
    texture_shift,
    unpack_region,
)
from .stage_registration import stage_signature


def challenge(spindles, limit, axes):
    """Select a single available direction with enough commissioned and user-specified travel."""
    candidates = []
    for axis in axes:
        s = spindles[axis]
        idle(s)
        start = s["absolute_pulses"]
        for sign, headroom in ((1, s["upper"] - start), (-1, start - s["lower"])):
            step = min(limit, s["max_move"], headroom)
            if step >= 5:
                candidates.append((step, headroom, axis, sign))
    if not candidates:
        raise ValueError("No commissioned X or Y probe fits the requested budget.")
    step, _, axis, sign = max(candidates, key=lambda c: c[:2])
    return axis, sign * step


def stable_optics_and_camera(frames):
    initial = frames[0]
    signature = stage_signature(initial)
    first_scope = initial["stage_reference"]
    seat = initial["objective_identity"]["before"]
    previous = None
    last_time = -math.inf
    for f in frames:
        m = f["sensor"]
        before, after = (f["objective_identity"][k] for k in ("before", "after"))
        if (
            stage_signature(f) != signature
            or f["stage_reference"]["custody"] != first_scope["custody"]
            or any(
                f["objective_identity"][k] != initial["objective_identity"][k]
                for k in ("barrel_id", "registration")
            )
            or any(
                before[k] != after[k] or before[k] != seat[k]
                for k in ("uid", "boot", "objective", "service_epoch", "seat_epoch")
            )
        ):
            raise ValueError(
                "Slide custody, lens seating, optical settings or camera identity changed."
            )
        stamp = (m["sequence"], m["device_timestamp_us"])
        barrier = (m["barrier_sequence"], m["barrier_device_timestamp_us"])
        if (
            not advanced(previous, barrier)
            or not advanced(barrier, stamp)
            or not last_time <= timestamp(m["request_utc"]) <= timestamp(m["pull_utc"])
        ):
            raise ValueError("Independent fresh frame timing was unavailable.")
        last_time, previous = timestamp(m["pull_utc"]), stamp
    for name in ("frame_id", "operation_id"):
        if len({f["sensor"][name] for f in frames}) != len(frames):
            raise ValueError("An observation was reused across acquisitions.")


async def native_view(client, rid, frame, box):
    m = frame["sensor"]
    x, y, w, h = box
    response = await client.call_tool(
        "inspect_specimen_region",
        dict(
            run_id=rid,
            frame_id=m["frame_id"],
            source_sha256=m["sha256"],
            x=x,
            y=y,
            width=w,
            height=h,
        ),
    )
    if response.isError:
        raise RuntimeError(response.content[0].text)
    receipt = response.structuredContent["result"]
    if (
        receipt["source_sha256"] != m["sha256"]
        or receipt["frame_id"] != m["frame_id"]
        or receipt["operation_id"] != m["operation_id"]
        or receipt["box_xywh"] != list(box)
    ):
        raise ValueError("The native region does not belong to the requested capture.")
    (png,) = (part for part in response.content if part.type == "image")
    counts = unpack_region(receipt, png.data)
    return receipt, counts


def validate_inspection(
    *, max_probe_pulses, minimum_drop=0.12, box=None, inspection_id=""
):
    if type(max_probe_pulses) is not int or not 5 <= max_probe_pulses <= 85:
        raise ValueError("The optical challenge budget must be 5 to 85 pulses.")
    if not math.isfinite(minimum_drop) or not 0 < minimum_drop < 1:
        raise ValueError(
            "Set the minimum dark contrast as a fraction of native full scale."
        )
    if box is not None and (
        len(box) != 4
        or any(type(v) is not int for v in box)
        or min(box[:2]) < 0
        or not all(192 <= v <= 1024 for v in box[2:])
    ):
        raise ValueError(
            "Select a native analysis area 192–1024 photosites on each side."
        )
    if not isinstance(inspection_id, str) or len(inspection_id) > 100:
        raise ValueError("Choose an inspection ID up to 100 characters.")


async def _inspect_once(
    client,
    rid,
    *,
    max_probe_pulses,
    minimum_drop=0.12,
    box=None,
    identity=None,
    inspection_id="",
    alternate_axis=None,
    previous_return=None,
):
    validate_inspection(
        max_probe_pulses=max_probe_pulses,
        minimum_drop=minimum_drop,
        box=box,
        inspection_id=inspection_id,
    )
    plan = json.dumps(
        [
            max_probe_pulses,
            minimum_drop,
            box,
            inspection_id,
            identity[0] if identity else None,
        ]
    )
    prefix = "spot-" + hashlib.sha256(plan.encode()).hexdigest()[:12] + "-"
    if alternate_axis:
        prefix += alternate_axis + "-"
    frames, keys, receipts, views = [], [], [], []
    exposure_us = None
    rejected_exposures = []

    async def act(tool, key, reason, **args):
        return await call(
            client, tool, run_id=rid, key=prefix + key, reason=reason, **args
        )

    async def capture(key, why):
        trial = {} if exposure_us is None else dict(exposure_us=exposure_us)
        f = await act("capture_stage_reference", key, why, **trial)
        if identity:
            match_glass(identity[1], f["stage_reference"]["custody"])
        frames.append(f)
        keys.append(prefix + key)
        return f

    async def read_views():
        for frame in frames[len(views) :]:
            receipt, counts = await native_view(client, rid, frame, box)
            receipts.append(receipt)
            views.append(features(counts, receipt, minimum_drop))

    async def remember(result, summary):
        if identity:
            summary = f"Glass {identity[1]['slide_uid']}. " + summary
        evidence = ([identity[0]] if identity else []) + keys
        if result.get("marks"):
            source = frames[0]["sensor"]
            labels = {
                "moves_with_glass": "Moves with glass",
                "image_fixed": "Image-fixed",
                "inconclusive": "Unresolved",
            }
            points = [
                dict(x=m["xy"][0], y=m["xy"][1], label=labels[m["classification"]])
                for m in result["marks"]
            ]
            annotated = await act(
                "annotate_specimen",
                "marks",
                "Mark the classified spots on the original stationary exposure.",
                frame_key=keys[0],
                frame_id=source["frame_id"],
                source_sha256=source["sha256"],
                points=points,
            )
            result["annotation"] = annotated["specimen_annotation"]
            evidence.append(prefix + "marks")
        await act(
            "remember_observation",
            "finding",
            "Retain the inspection result with its independent source exposures.",
            topic="inspection.dark-marks",
            note=summary,
            evidence_keys=evidence,
        )
        return dict(
            run_id=rid,
            minimum_drop=minimum_drop,
            max_probe_pulses=max_probe_pulses,
            **result,
            summary=summary,
            frames=receipts,
            capture_keys=keys,
            **(
                {
                    "rejected_exposures": rejected_exposures,
                    "selected_exposure_us": exposure_us,
                }
                if rejected_exposures
                else {}
            ),
            **(
                {"slide_uid": identity[1]["slide_uid"], "identity_key": identity[0]}
                if identity
                else {}
            ),
        )

    a = await capture("initial", "Locate compact dark marks in the stationary field.")
    m = a["sensor"]
    if box is None:
        w, h = min(m["width"], 512), min(m["height"], 512)
        box = [(m["width"] - w) // 2, (m["height"] - h) // 2, w, h]
    if box[0] + box[2] > m["width"] or box[1] + box[3] > m["height"]:
        return await remember(
            dict(status="inconclusive", probe=None, marks=[]),
            "The requested analysis rectangle extends outside the native field.",
        )
    try:
        await read_views()
    except FieldQuality as err:
        if err.exposure_multiplier is None:
            return await remember(
                dict(status="inconclusive", probe=None, marks=[]), str(err)
            )
        limits = (
            await act(
                "read_pose",
                "exposure-limits",
                "Read the camera integration limits after an inadequate exposure.",
            )
        )["camera_exposure_limits"]
        exposure_us = min(
            limits["max_us"],
            max(limits["min_us"], round(m["exposure_us"] * err.exposure_multiplier)),
        )
        if exposure_us == m["exposure_us"]:
            return await remember(
                dict(status="inconclusive", probe=None, marks=[]),
                "The exposure is already at its usable bound.",
            )
        rejected_exposures.append(
            dict(reason=str(err), source=receipts[0], command_key=keys[0])
        )
        initial = a["stage_reference"]
        frames.clear()
        keys.clear()
        receipts.clear()
        a = await capture(
            "adjusted-initial",
            "Use one bounded temporary exposure, verify its restoration and recheck the field.",
        )
        if a["stage_reference"] != initial:
            raise ValueError(
                "The slide, stage or optics changed while selecting the integration time."
            )
    await capture("repeat", "Check which marks persist in a second exposure at rest.")
    stable_optics_and_camera(frames)
    origin_spindles = a["stage_reference"]["spindles"]
    if origin_spindles != frames[1]["stage_reference"]["spindles"]:
        raise ValueError("The repeat exposure has a different spindle pose.")
    try:
        await read_views()
    except FieldQuality as err:
        return await remember(
            dict(status="inconclusive", probe=None, marks=[]), str(err)
        )
    if not any(matches(p, views[1]["spots"]) for p in views[0]["spots"]):
        return await remember(
            dict(status="no_repeatable_marks", probe=None, marks=[]),
            "Two stationary exposures showed no repeatable compact dark mark at the requested contrast in this region.",
        )
    try:
        if previous_return is not None:
            stable_optics_and_camera([previous_return, *frames])
            if previous_return["stage_reference"]["spindles"] != origin_spindles:
                raise ValueError(
                    "The previous return and new origin have different spindle coordinates."
                )
            header, source = await native_view(client, rid, previous_return, box)
            prior = features(source, header, minimum_drop)
            if math.hypot(*texture_shift(prior, views[0])["shift_xy_px"]) > 1.2:
                raise ValueError(
                    "The new origin has shifted since the previous return."
                )
        at_rest = texture_shift(*views)
        if math.hypot(*at_rest["shift_xy_px"]) > 1.2:
            raise ValueError(
                "The reference field shifted between stationary exposures."
            )
    except ValueError as err:
        return await remember(
            dict(status="inconclusive", probe=None, marks=[]),
            "Stage challenge withheld. " + str(err),
        )
    pose = await act(
        "read_pose",
        "pose",
        "Choose an axis with room for a reversible stage challenge.",
    )
    spindles = pose["state"]["spindles"]
    for axis, initial in origin_spindles.items():
        if any(spindles[axis][k] != v for k, v in initial.items()):
            raise ValueError(
                "The live spindle pose differs from the acquired reference."
            )
    axes = (alternate_axis,) if alternate_axis else ("AX03", "AX04")
    axis, pulses = challenge(spindles, max_probe_pulses, axes)
    start = origin_spindles[axis]
    await act(
        "drive_pod",
        "displace",
        f"Displace the textured field using {axis} by {pulses:+d} commissioned pulses.",
        axis=axis,
        pulses=pulses,
        from_frame_key=keys[-1],
    )
    await capture(
        "moved",
        "Acquire the displaced field to distinguish glass motion from image-fixed marks.",
    )
    await capture(
        "moved-repeat", "Confirm each displaced mark in an independent second exposure."
    )
    stable_optics_and_camera(frames)
    displaced = frames[-1]["stage_reference"]["spindles"]
    end = displaced[axis]
    if (
        displaced != frames[-2]["stage_reference"]["spindles"]
        or end["absolute_pulses"] != start["absolute_pulses"] + pulses
        or (end["encoder_edges"] - start["encoder_edges"])
        * pulses
        * spindles[axis]["encoder_sign"]
        <= 0
        or any(displaced[k] != v for k, v in origin_spindles.items() if k != axis)
    ):
        raise ValueError(
            "The stage challenge lacks its stationary spindle and signed encoder witnesses."
        )
    await act(
        "drive_pod",
        "return",
        "Return by the witnessed stage displacement and reacquire the starting field.",
        axis=axis,
        pulses=-pulses,
        from_frame_key=keys[-1],
    )
    await capture(
        "return-image", "Verify the original field and test each mark after reversal."
    )
    stable_optics_and_camera(frames)
    probe = dict(
        axis=axis,
        pulses=pulses,
        origin=start,
        displaced=end,
        returned=frames[-1]["stage_reference"]["spindles"][axis],
    )
    try:
        await read_views()
        if frames[-1]["stage_reference"]["spindles"] != origin_spindles:
            raise ValueError(
                "The return spindle coordinates do not match the starting field."
            )
        result = classify(*views)
    except UnresolvedProbe as err:
        # classify already witnessed the rest, both challenge exposures and
        # return optically. Only offer the other axis within its own bounds.
        other = "AX04" if axis == "AX03" else "AX03"
        try:
            challenge(spindles, max_probe_pulses, (other,))
        except ValueError:
            other = None
        return await remember(
            dict(status="inconclusive", probe=probe, marks=[], alternate_axis=other),
            str(err),
        )
    except ValueError as err:
        return await remember(
            dict(status="inconclusive", probe=probe, marks=[]),
            "The inspection could not assign a mark to the slide or image. " + str(err),
        )
    labels = [p["classification"] for p in result["marks"]]
    summary = (
        f"Within native rectangle {list(box)}, {labels.count('moves_with_glass')} marks moved with the glass, "
        f"{labels.count('image_fixed')} stayed fixed in the image, and {labels.count('inconclusive')} were unresolved."
    )
    status = (
        "classified" if any(v != "inconclusive" for v in labels) else "inconclusive"
    )
    return await remember(dict(status=status, probe=probe, **result), summary)


async def inspect(client, rid, **options):
    first = await _inspect_once(client, rid, **options)
    if not first.get("alternate_axis"):
        return first
    # Each pass has distinct command keys and its own fresh origin, custody,
    # clearance, encoder and optical checks. A second failure ends the survey.
    previous = (
        await call(client, "recover_command", run_id=rid, key=first["capture_keys"][-1])
    )["command"]
    if not previous or previous["state"] != "completed":
        raise ValueError(
            "The previous motion challenge lacks its original completed return exposure."
        )
    second = await _inspect_once(
        client,
        rid,
        alternate_axis=first["alternate_axis"],
        previous_return=previous["receipt"],
        **options,
    )
    second.pop("alternate_axis", None)
    if second["status"] != "classified":
        second["status"] = "inconclusive"
    second["previous_probe"] = first
    return second


async def main(args):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "triAct.console.agent_stdio", "--url", args.url],
    )
    async with stdio_client(params) as pipes, ClientSession(*pipes) as client:
        await client.initialize()
        rid = args.run_id
        if not rid:
            run = await call(
                client,
                "open_session",
                backend="installed",
                cassette=True,
                goal="Determine which dark marks move with the textured glass and which remain fixed in the image.",
            )
            rid = run["id"]
        print(f"Run {rid}", file=sys.stderr, flush=True)
        options = dict(
            max_probe_pulses=args.max_probe_pulses,
            minimum_drop=args.minimum_drop,
            box=args.box,
            inspection_id=args.inspection_id,
        )
        if args.cassette or args.slots:
            from .spot_cassette import inspect_cassette

            result = await inspect_cassette(client, rid, args.slots, **options)
        else:
            result = await inspect(client, rid, **options)
        print(json.dumps(result, indent=2, allow_nan=False))
        await call(
            client,
            "finish_session",
            run_id=rid,
            key="finish-spot-inspection",
            summary=result["summary"],
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--run-id", help="Use the same existing live agent session.")
    parser.add_argument(
        "--inspection-id",
        default="",
        help="Choose a distinct ID for a new intention in an existing run.",
    )
    parser.add_argument(
        "--cassette",
        action="store_true",
        help="Inspect all occupied shelves from an empty stage.",
    )
    parser.add_argument(
        "--slots",
        type=int,
        nargs="+",
        help="Inspect the occupied shelves in this list.",
    )
    parser.add_argument(
        "--box", nargs=4, type=int, metavar=("X", "Y", "WIDTH", "HEIGHT")
    )
    parser.add_argument("--max-probe-pulses", required=True, type=int)
    parser.add_argument("--minimum-drop", type=float, default=0.12)
    asyncio.run(main(parser.parse_args()))
