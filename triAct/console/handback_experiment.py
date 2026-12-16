"""Resume observation of a registered marked glass after an interrupted stage move."""

import argparse
import asyncio
import json
import sys
from uuid import uuid4

from .gauge_experiment import call


async def resume_observation(
    client, previous_run, move_key, registration_run, registration_key, *, run_id=None
):
    history = await call(client, "recover_command", run_id=previous_run, key=move_key)
    old = history["command"]
    if not old or old["state"] not in ("outcome_unknown", "reported_error"):
        raise ValueError(
            "Select a dispatched stage move that ended with an error or an unknown outcome."
        )
    intent = old["arguments"]
    axis = intent.get("axis")
    if intent.get("action") != "drive" or axis not in ("AX03", "AX04"):
        raise ValueError(
            "This observation workflow requires an interrupted X or Y drive."
        )
    opened_here = False
    if not run_id:
        if history["session_open"]:
            # A fatal motion fault settles before the worker releases the run.
            # Allow that final disposition to arrive before choosing its owner.
            for _ in range(20):
                await asyncio.sleep(0.1)
                history = await call(
                    client, "recover_command", run_id=previous_run, key=move_key
                )
                if not history["session_open"]:
                    break
        if history["session_open"]:
            run_id = previous_run
        else:
            opened = await call(
                client,
                "open_session",
                backend="installed",
                cassette=True,
                goal="Recover the current optical field from two photographs after an interrupted stage move.",
            )
            run_id = opened["id"]
            opened_here = True
    try:
        return await observe_settled_field(
            client,
            run_id,
            previous_run,
            move_key,
            registration_run,
            registration_key,
            old,
            axis,
        )
    except Exception:
        if opened_here:
            from contextlib import suppress

            with suppress(Exception):
                await call(
                    client,
                    "finish_session",
                    run_id=run_id,
                    key="finish-inconclusive-handback",
                    summary="The interrupted command is archived. The new optical location could not be established.",
                )
        raise


async def observe_settled_field(
    client,
    run_id,
    previous_run,
    move_key,
    registration_run,
    registration_key,
    old,
    axis,
):
    # A hand can change the field between calls about the very same failed move.
    # Keep each observation independently recoverable in the command journal.
    prefix = f"handback-{uuid4().hex}-"

    async def act(name, suffix, reason, **args):
        return await call(
            client, name, run_id=run_id, key=prefix + suffix, reason=reason, **args
        )

    pose = await act(
        "read_pose",
        "pose",
        "Read the live pod identity and motor condition before looking for the slide.",
    )
    spindle = pose["state"]["spindles"][axis]
    if (
        not spindle.get("clutch_required")
        or spindle.get("clutch_state") == "unsupported"
    ):
        raise ValueError("The affected stage axis requires a fitted clutch reader.")
    # Keep each completed observation window available under its own key.
    evidence = [prefix + "pose"]
    for index in range(5):
        suffix = f"observe-{index + 1}"
        observation = (
            await act(
                "observe_handwheel",
                suffix,
                "Observe the clutch, event counter, encoder and actual motor voltage.",
                axis=axis,
                duration_ms=900,
            )
        )["handwheel"]
        final = observation["final"]
        evidence.append(prefix + suffix)
        if (
            final["clutch_state"] == "engaged"
            and not final["motor_permit"]
            and 0 <= final["vm_mv"] < 1000
        ):
            break
    result = dict(
        run_id=run_id,
        previous_run=previous_run,
        move_key=move_key,
        previous_outcome=old["state"],
        axis=axis,
        previous_request_pulses=old["arguments"]["pulses"],
        clutch=final,
        evidence_keys=evidence,
    )
    if (
        final["clutch_state"] != "engaged"
        or final["motor_permit"]
        or not 0 <= final["vm_mv"] < 1000
    ):
        result.update(
            status="awaiting_settled_stage",
            summary=f"{axis} is {final['clutch_state']} at {final['vm_mv']} mV. Optical location is pending.",
        )
    else:
        try:
            location = (
                await act(
                    "photograph_stage_landmark",
                    "locate",
                    "Locate the registered glass using the stationary field and independent texture.",
                    registration_run=registration_run,
                    registration_key=registration_key,
                )
            )["passive_location"]
        except RuntimeError:
            attempt = (
                await call(
                    client, "recover_command", run_id=run_id, key=prefix + "locate"
                )
            )["command"]
            if not attempt or attempt["state"] != "reported_error":
                raise
            result.update(
                status="inconclusive",
                summary="The field could not be located. " + attempt["error"],
            )
        else:
            x, y = location["field_offset_xy_px"]
            evidence.append(prefix + "locate")
            result.update(
                status="located",
                location=location,
                observed_by_unix_ns=location["samples"][-1]["witnesses"]["after"][
                    "observed_unix_ns"
                ],
                summary=f"The two photographs placed the marked field ({x:+.2f}, {y:+.2f}) native pixels from the last registration exposure. The previous move remains recorded as {old['state']}.",
            )
    await act(
        "remember_observation",
        "note",
        "Keep the partial command history and independent new observations available.",
        topic="stage.handback",
        note=f"Earlier run {previous_run}, command {move_key}. " + result["summary"],
        evidence_keys=evidence,
    )
    return result


async def main(args):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "triAct.console.agent_stdio", "--url", args.url],
    )
    async with stdio_client(params) as pipes, ClientSession(*pipes) as client:
        await client.initialize()
        result = await resume_observation(
            client,
            args.previous_run,
            args.move_key,
            args.registration_run or args.previous_run,
            args.registration_key,
            run_id=args.run_id,
        )
        print(json.dumps(result, indent=2))
        if result["run_id"] != args.previous_run and not args.run_id:
            await call(
                client,
                "finish_session",
                run_id=result["run_id"],
                key="finish-handback",
                summary=result["summary"],
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous_run")
    parser.add_argument("move_key")
    parser.add_argument("registration_key")
    parser.add_argument(
        "--registration-run",
        help="Run holding the saved stage map, if different from the interrupted run.",
    )
    parser.add_argument(
        "--run-id", help="Use an already-open installed run for the new observations."
    )
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    asyncio.run(main(parser.parse_args()))
