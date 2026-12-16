"""Inspect a set of stage fields and revisit the strongest repeatable dark feature on loaded dry glass."""

import argparse
import asyncio
import hashlib
import json
import math
import sys

from .field_review import validate_request
from .gauge_experiment import call
from .spot_cassette import empty_stage


def field_separation(first, other):
    """Lower bound on distance between two independently located field centers."""
    return (
        math.dist(first["xy_mm"], other["xy_mm"])
        - first["uncertainty_mm"]
        - other["uncertainty_mm"]
    )


def select_revisit(fields):
    """Return the strongest observed field index and any required departure waypoint."""
    eligible = [
        i
        for i, field in enumerate(fields)
        if field["status"] == "observed" and field["marks"]
    ]
    if not eligible:
        return None, None
    selected = max(eligible, key=lambda i: fields[i]["score"])
    if (
        selected != len(fields) - 1
        and field_separation(fields[selected], fields[-1]) > 0
    ):
        return selected, None
    departure = max(
        (i for i in range(len(fields)) if i != selected),
        key=lambda i: field_separation(fields[selected], fields[i]),
    )
    return selected, departure


def plan(points, tolerance_mm, minimum_drop, box, survey_id, slot=None):
    if slot is not None and (type(slot) is not int or not 1 <= slot <= 6):
        raise ValueError("Choose an enrolled cassette shelf from 1 to 6.")
    if not isinstance(survey_id, str) or len(survey_id) > 100:
        raise ValueError("Use a survey identifier up to 100 characters.")
    if (
        not 2 <= len(points)
        or any(
            not isinstance(p, (list, tuple))
            or len(p) != 2
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in p)
            for p in points
        )
        or len(set(map(tuple, points))) != len(points)
    ):
        raise ValueError(
            "Specify at least two distinct finite X/Y waypoint pairs in millimetres."
        )
    if (
        type(tolerance_mm) not in (int, float)
        or not math.isfinite(tolerance_mm)
        or tolerance_mm <= 0
    ):
        raise ValueError(
            "Supply a positive finite radial positioning tolerance in millimetres."
        )
    validate_request(
        dict(
            frame_keys=["a", "b"],
            minimum_drop=minimum_drop,
            **({"box": box} if box is not None else {}),
        )
    )
    goal = [points, tolerance_mm, minimum_drop, box, survey_id]
    if slot is not None:
        goal.append(slot)
    return (
        "fields-"
        + hashlib.sha256(
            json.dumps(goal, sort_keys=True, allow_nan=False).encode()
        ).hexdigest()[:16]
        + "-"
    )


async def survey(
    client,
    rid,
    points,
    *,
    tolerance_mm,
    minimum_drop=0.12,
    box=None,
    survey_id="",
    slot=None,
):
    """All stage, focus, camera, pixel review and memory interactions use public microscope tools."""
    prefix = plan(points, tolerance_mm, minimum_drop, box, survey_id, slot)

    async def act(tool, key, reason, **args):
        return await call(
            client, tool, run_id=rid, key=prefix + key, reason=reason, **args
        )

    limits = (
        await act(
            "read_stage_workspace",
            "workspace",
            "Check every requested field against the registered carriage travel.",
        )
    )["stage_workspace"]
    for x, y in points:
        if not (
            limits["x_min"] <= x <= limits["x_max"]
            and limits["y_min"] <= y <= limits["y_max"]
        ):
            raise ValueError(
                f"Requested field ({x:g}, {y:g}) mm is outside the calibrated stage travel."
            )
    loaded = None

    async def approach_dock(phase):
        return (
            await act(
                "position_stage",
                phase + "-dock",
                "Position the stage at the registered loader dock.",
                x_mm=dock["target_x_mm"],
                y_mm=dock["target_y_mm"],
                tolerance_mm=min(tolerance_mm, dock["capture_tolerance_mm"]),
            )
        )["stage_position"]

    if slot is not None:
        dock = (
            await act(
                "read_loader_dock",
                "dock",
                "Read the independent loader dock registration.",
            )
        )["loader_dock"]
        if not dock["matches_installation"]:
            raise ValueError(
                "Register the loader capture window on this microscope before cassette exchange."
            )
        initial = (
            await act(
                "read_inventory",
                "inventory",
                "Identify the requested registered shelf and verify empty stage custody.",
            )
        )["loader"]
        if (
            not empty_stage(initial)
            or not initial["slots"][slot - 1]
            or initial["slots"] != initial["registered_slots"]
        ):
            raise ValueError(
                "Begin with an empty stage and the enrolled glass in its named shelf."
            )
        alias = initial["slots"][slot - 1]
        await approach_dock("load")
        loaded = (
            await act(
                "transfer_slide",
                "load",
                "Seat the requested shelf’s registered glass at the dock.",
                direction="load",
                slide_id=alias,
                slot_number=slot,
                expected_tick=initial["revision"],
            )
        )["loader"]
        if loaded["stage"] != alias or loaded["revision"] != initial["revision"] + 1:
            raise ValueError(
                "The loader did not confirm the requested glass and custody revision."
            )
    await act(
        "park_field_focus",
        "initial-park",
        "Verify the focus park and loader clearance before lateral travel.",
    )
    settings = {"minimum_drop": minimum_drop}
    if box is not None:
        settings["box"] = box

    async def move(key, point, reason):
        return (
            await act(
                "position_stage",
                key,
                reason,
                x_mm=point[0],
                y_mm=point[1],
                tolerance_mm=tolerance_mm,
            )
        )["stage_position"]

    signature = None

    async def visit(name, point, reason, reference=None):
        nonlocal signature
        waypoint = await move(name + "-xy", point, reason)
        focused = (
            await act(
                "autofocus",
                name + "-focus",
                "Find and confirm the image focus at this field.",
            )
        )["autofocus_receipt"]
        keys = []
        for role in ("first", "repeat"):
            key = name + "-" + role
            await act(
                "capture",
                key,
                "Acquire a fresh located specimen exposure for the field comparison.",
                at_stage_key=prefix + name + "-xy",
            )
            keys.append(prefix + key)
        # Subsequent data processing can take place with the slide parked.
        await act(
            "park_field_focus",
            name + "-park",
            "Return focus to the surveyed park and verify the loader clearance.",
        )
        inspected = (
            await act(
                "inspect_metric_field",
                name + "-review",
                "Compare the two original exposures and their carriage measurements.",
                frame_keys=keys,
                **settings,
                **({"reference_key": reference} if reference else {}),
            )
        )["metric_field"]
        if signature is not None and inspected["configuration_sha256"] != signature:
            raise ValueError(
                "The camera configuration, optical setup or slide custody changed across survey fields."
            )
        if loaded and (
            inspected["custody"]["stage"] != alias
            or inspected["custody"]["revision"] != loaded["revision"]
            or inspected["custody"]["controller_boot"] != loaded["controller_boot"]
        ):
            raise ValueError(
                "The specimen camera observed a different slide custody than the requested transfer."
            )
        signature = inspected["configuration_sha256"]
        if inspected["marks"] and inspected["status"] in ("observed", "reobserved"):
            source = inspected["sources"][0]
            await act(
                "annotate_specimen",
                name + "-marks",
                "Mark the compact dark features repeated in both original exposures.",
                frame_key=keys[0],
                frame_id=source["frame_id"],
                source_sha256=source["pixel_sha256"],
                points=[
                    dict(x=m["xy"][0], y=m["xy"][1], label=f"Dark mark {i + 1}")
                    for i, m in enumerate(inspected["marks"])
                ],
            )
        note = (
            f"Inspected the field at X {inspected['xy_mm'][0]:+.3f} mm, Y {inspected['xy_mm'][1]:+.3f} mm. "
            + (
                f"{len(inspected['marks'])} repeatable compact dark marks."
                if inspected["status"] != "unresolved"
                else inspected["reason"]
            )
        )
        await act(
            "remember_observation",
            name + "-note",
            "Retain the field finding with both native specimen exposures.",
            topic="survey.field",
            note=note,
            evidence_keys=[prefix + name + "-review", *keys],
        )
        return dict(
            field=inspected,
            focus_pulses=focused["best_position_pulses"],
            review_key=prefix + name + "-review",
            position_key=prefix + name + "-xy",
            pulses_issued=waypoint["pulses_issued"],
        )

    records = []
    for i, p in enumerate(points):
        records.append(
            await visit(
                f"field-{i + 1}",
                p,
                f"Inspect requested field {i + 1} at X {p[0]:+.3f} mm, Y {p[1]:+.3f} mm.",
            )
        )
    selected, departure_index = select_revisit([r["field"] for r in records])
    unresolved = [
        i + 1 for i, r in enumerate(records) if r["field"]["status"] == "unresolved"
    ]
    result = dict(
        run_id=rid,
        fields=records,
        unresolved_fields=unresolved,
        selected_field=None,
        revisit=None,
        stage_travel_sha256=limits["digest"],
    )
    evidence = [r["review_key"] for r in records]
    if selected is not None:
        original = records[selected]["field"]
        result["selected_field"] = selected + 1

        # The final observation must follow a demonstrable departure, even when
        # the strongest candidate happened to be the last field inspected.
        if departure_index is None:
            departure = records[-1]["field"]
            departure_key = records[-1]["position_key"]
        else:
            d = await move(
                "departure",
                points[departure_index],
                "Leave the selected field and verify a distinct physical carriage position before returning.",
            )
            departure = dict(
                xy_mm=d["measured_xy_mm"], uncertainty_mm=d["uncertainty_mm"]
            )
            departure_key = prefix + "departure"
        bound = field_separation(original, departure)
        result["departure"] = dict(
            command_key=departure_key,
            xy_mm=departure["xy_mm"],
            minimum_separation_mm=bound,
        )
        evidence.append(departure_key)
        if bound <= 0:
            result.update(
                status="unresolved",
                summary="The carriage uncertainty did not establish a distinct departure from the selected field.",
            )
        else:
            ret = await visit(
                "return",
                original["xy_mm"],
                f"Revisit field {selected + 1}. Its strongest repeatable mark had a contrast drop of {original['score']:.3f} of full ADC range.",
                reference=records[selected]["review_key"],
            )
            result["revisit"] = ret
            evidence.append(ret["review_key"])
            if ret["field"]["status"] == "reobserved":
                result.update(
                    status="reobserved",
                    summary=f"Reobserved the strongest repeatable dark mark from field {selected + 1} after a verified stage departure.",
                )
            else:
                result.update(
                    status=ret["field"]["status"], summary=ret["field"]["reason"]
                )
    elif unresolved:
        result.update(
            status="inconclusive",
            summary="No repeatable compact dark mark was established across the readable fields.",
        )
    else:
        result.update(
            status="no_marks",
            summary=f"No repeatable compact dark mark met the {minimum_drop:g} full-scale contrast threshold in the {len(records)} sampled fields.",
        )
    if unresolved:
        result["summary"] += (
            " Unresolved field numbers: " + ", ".join(map(str, unresolved)) + "."
        )
    if loaded:
        landing = await approach_dock("return")
        stowed = (
            await act(
                "transfer_slide",
                "unload",
                "Return the surveyed glass to its original registered shelf.",
                direction="return",
                slide_id=alias,
                slot_number=slot,
                expected_tick=loaded["revision"],
            )
        )["loader"]
        if (
            not empty_stage(stowed)
            or stowed["slots"] != initial["slots"]
            or stowed["revision"] != loaded["revision"] + 1
        ):
            raise ValueError(
                "The cassette return did not restore the original registered inventory."
            )
        result["cassette"] = dict(
            slot=slot,
            stage_alias=alias,
            loaded_revision=loaded["revision"],
            returned_revision=stowed["revision"],
            dock_sha256=dock["receipt_sha256"],
            return_xy_mm=landing["measured_xy_mm"],
        )
        evidence.extend([prefix + "load", prefix + "unload"])
    for start in range(0, len(evidence), 8):
        await act(
            "remember_observation",
            f"result-{1 + start // 8}",
            "Save the survey conclusion with its field evidence.",
            topic="survey.result",
            note=result["summary"],
            evidence_keys=evidence[start : start + 8],
        )
    return result


async def run(args):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    plan(
        args.field,
        args.tolerance_mm,
        args.minimum_drop,
        args.box,
        args.survey_id,
        args.slot,
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "triAct.console.agent_stdio", "--url", args.url],
    )
    async with stdio_client(params) as channels, ClientSession(*channels) as client:
        await client.initialize()
        rid = args.run_id
        if not rid:
            rid = (
                await call(
                    client,
                    "open_session",
                    backend="installed",
                    cassette=True,
                    goal="Survey the selected dry glass fields and revisit the strongest repeatable dark mark.",
                )
            )["id"]
        print(f"Run {rid}", file=sys.stderr, flush=True)
        result = await survey(
            client,
            rid,
            args.field,
            tolerance_mm=args.tolerance_mm,
            minimum_drop=args.minimum_drop,
            box=args.box,
            survey_id=args.survey_id,
            slot=args.slot,
        )
        await call(
            client,
            "finish_session",
            run_id=rid,
            key=plan(
                args.field,
                args.tolerance_mm,
                args.minimum_drop,
                args.box,
                args.survey_id,
                args.slot,
            )
            + "finish",
            summary=result["summary"],
        )
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--run-id")
    parser.add_argument("--survey-id", default="")
    parser.add_argument(
        "--slot",
        type=int,
        help="Load this registered cassette shelf and return the glass to it after the survey.",
    )
    parser.add_argument(
        "--field",
        action="append",
        nargs=2,
        type=float,
        required=True,
        metavar=("X_MM", "Y_MM"),
    )
    parser.add_argument("--tolerance-mm", type=float, required=True)
    parser.add_argument("--minimum-drop", type=float, default=0.12)
    parser.add_argument(
        "--box", nargs=4, type=int, metavar=("X", "Y", "WIDTH", "HEIGHT")
    )
    asyncio.run(run(parser.parse_args()))
