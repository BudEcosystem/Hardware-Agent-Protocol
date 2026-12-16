"""External MCP client for an unattended, two-glass dimensional comparison."""

import argparse
import asyncio
import hashlib
import json
import math
import sys

from triAct.loader.identity.codes import payload


async def call(client, tool, **arguments):
    reply = await client.call_tool(tool, arguments)
    if reply.isError:
        raise RuntimeError(f"{tool} refused: {reply.content[0].text}")
    return reply.structuredContent["result"]


def validate_goal(glass, objectives, max_uncertainty_um):
    if len(glass) != 2 or len(set(glass)) != 2:
        raise ValueError("Specify two different marked slides.")
    for uid in glass:
        payload(uid)
    if (
        not objectives
        or len(set(objectives)) != len(objectives)
        or any(x not in (4, 10, 20, 40) for x in objectives)
    ):
        raise ValueError("Supply a sequence of distinct registered dry objectives.")
    if not math.isfinite(max_uncertainty_um) or max_uncertainty_um <= 0:
        raise ValueError(
            "Supply a positive maximum standard uncertainty in micrometres."
        )


async def compare(client, run_id, glass, objectives, max_uncertainty_um):
    """Stable command keys allow reconnecting to the same live agent session."""
    validate_goal(glass, objectives, max_uncertainty_um)
    plan = json.dumps(
        [list(glass), list(objectives), max_uncertainty_um], allow_nan=False
    )
    prefix = "gauge-" + hashlib.sha256(plan.encode()).hexdigest()[:16] + "-"

    async def act(tool, step, reason, **args):
        return await call(
            client, tool, run_id=run_id, key=prefix + step, reason=reason, **args
        )

    pose = await act(
        "read_pose",
        "start",
        "Read the fitted lenses and starting camera path before choosing a survey objective.",
    )
    settings = pose["state"]["referenced_settings"]
    original = int(settings["objective"])
    original_path = settings.get("beam_path")
    if original_path not in ("ocular", "camera"):
        raise ValueError("Start at a registered camera or ocular detent.")
    offered = pose["commissioned_axes"]["AX05"]["settings"]
    if any(str(n) not in offered for n in objectives):
        raise ValueError(
            "The requested objective sequence is unavailable on this instrument."
        )
    measured = []
    steps = []
    for uid in glass:
        search = "find-" + uid
        match = await act(
            "find_and_load_slide",
            search,
            f"Read the cassette labels and seat the glass marked {uid}.",
            slide_uid=uid,
        )
        selection = match["slide_selection"]
        if selection["status"] != "loaded":
            steps.append(dict(slide_uid=uid, status="not_found"))
            break
        current = original
        if original_path != "camera":
            await act(
                "set_optic",
                uid + "-camera",
                "Direct the image to the specimen camera.",
                control="beam_path",
                value="camera",
            )
        attempts = []
        chosen = None
        for n in objectives:
            if current != n:
                reason = (
                    f"Try the {n}× lens to resolve both rings and enough divisions."
                    if not attempts
                    else f"The previous field missed the measurement criterion. Try {n}× and reacquire the ruling."
                )
                await act("set_objective", f"{uid}-lens-{n}", reason, magnification=n)
                current = n
            step = f"{uid}-measure-{n}"
            receipt = await act(
                "measure_gauge",
                step,
                "Measure the ring separation against this slide's own certified divisions.",
                identity_key=prefix + search,
            )
            result = receipt["gauge_measurement"]
            fit = result["assessment"]
            accepted = fit["accepted"] and fit["uncertainty_um"] <= max_uncertainty_um
            attempts.append(
                dict(
                    objective=n,
                    status=result["status"],
                    within_goal=accepted,
                    reason=fit.get("reason"),
                    command_key=prefix + step,
                )
            )
            if accepted:
                chosen = dict(
                    slide_uid=uid,
                    objective=n,
                    spacing_um=fit["spacing_um"],
                    uncertainty_um=fit["uncertainty_um"],
                    command_key=prefix + step,
                )
                measured.append(chosen)
                break
        if current != original:
            await act(
                "set_objective",
                uid + "-restore",
                "Return to the starting dry lens before slide exchange.",
                magnification=original,
            )
        if original_path != "camera":
            await act(
                "set_optic",
                uid + "-restore-path",
                "Restore the initial beam selector detent.",
                control="beam_path",
                value=original_path,
            )
        returned = await act(
            "transfer_slide",
            uid + "-return",
            "Return the identified glass to its indexed source shelf.",
            direction="return",
            slide_id=selection["terminal_stage_alias"],
            slot_number=selection["matched_slot"],
            expected_tick=selection["terminal_revision"],
        )
        inv = returned["loader"]
        idx = selection["matched_slot"] - 1
        if (
            inv["stage"]
            or inv["slots"][idx] != selection["terminal_stage_alias"]
            or inv["revision"] != selection["terminal_revision"] + 1
            or inv["uncertain"]
        ):
            raise RuntimeError(
                "The return receipt did not confirm the original shelf and empty stage."
            )
        steps.append(
            dict(
                slide_uid=uid,
                attempts=attempts,
                shelf=idx + 1,
                returned_revision=inv["revision"],
                status="measured" if chosen else "inconclusive",
            )
        )
    result = dict(
        status="inconclusive",
        run_id=run_id,
        target_standard_uncertainty_um=max_uncertainty_um,
        steps=steps,
        measurements=measured,
    )
    if len(measured) == 2:
        delta = measured[1]["spacing_um"] - measured[0]["spacing_um"]
        upper = sum(r["uncertainty_um"] for r in measured)
        note = (
            f"The axial spacing on {glass[1]} minus that on {glass[0]} is {delta:+.3f} µm. "
            f"The standard uncertainty of the difference is at most {upper:.3f} µm under the two reported models."
        )
        await act(
            "remember_observation",
            "difference",
            "Store the signed comparison with the two accepted measurement receipts.",
            topic="gauge.comparison",
            note=note,
            evidence_keys=[r["command_key"] for r in measured],
        )
        result.update(
            status="measured",
            difference_um=delta,
            difference_standard_uncertainty_upper_um=upper,
            summary=note,
        )
    return result


async def run(args):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    validate_goal(args.glass, args.objectives, args.max_uncertainty_um)
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "triAct.console.agent_stdio", "--url", args.url],
    )
    async with stdio_client(server) as channels, ClientSession(*channels) as client:
        await client.initialize()
        run_id = args.run_id
        if not run_id:
            session = await call(
                client,
                "open_session",
                backend="installed",
                cassette=True,
                goal=f"Compare the axial ring spacing on {args.glass[0]} and {args.glass[1]}.",
            )
            run_id = session["id"]
        print(f"Run {run_id}", file=sys.stderr, flush=True)
        result = await compare(
            client, run_id, args.glass, args.objectives, args.max_uncertainty_um
        )
        await call(
            client,
            "finish_session",
            run_id=run_id,
            key="finish-gauge-experiment",
            summary=result.get(
                "summary",
                "The registered slides did not both meet the requested measurement criterion.",
            ),
        )
        print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("glass", nargs=2, metavar="UID")
    parser.add_argument(
        "--objectives", type=int, nargs="+", required=True, metavar="MAG"
    )
    parser.add_argument("--max-uncertainty-um", type=float, required=True)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument(
        "--run-id",
        help="Reconnect to this existing live session using the original goal arguments.",
    )
    asyncio.run(run(parser.parse_args()))
