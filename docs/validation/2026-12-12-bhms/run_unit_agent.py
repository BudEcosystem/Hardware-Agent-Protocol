"""Can a local model discover, compose and run its own read-only calibration program?"""
import argparse
import asyncio
import json
import tempfile
from itertools import product
from pathlib import Path

from bhms.bridges.ollama_tools import SYSTEM_PROMPT, Review, run_ollama_agent
from run_registry_lab import MODEL, PIN
from run_unit_lab import laboratory

# The initial prompts contain no target ID or numeric answer.
MODES = ("plain", "guided", "recovery", "example", "corrected", "direct")
TASKS = {"s00": ("microwatts", "uW", 130), "s02": ("degrees Celsius", "Cel", 0),
         "s03": ("degrees Fahrenheit", "[degF]", 77)}
GUIDE = (
    " For this read-only task, search with the station label and equipment role. Describe the exact device and "
    "fetch the program grammar with bhms_describe topic program-grammar. Write one inline v0.4 program with a fresh "
    "read, then a let step using convertTo on the entire observation. Return the converted number in program output. "
    "Use the registered unit code. The input is an empty closed object. Allow 3000 ms for the program. "
    "Supply a nonempty operation_key, arguments {} and wait_ms 5000. Do not take preliminary readings."
)
EXAMPLE = """
Use this sequence for the new task. Example for a DIFFERENT device measuring a length in metres.
1. bhms_find {"text":"table4 probe"}
2. bhms_describe {"device_id":"bench/table4"}
3. bhms_describe {"topic":"program-grammar"}
4. bhms_run_program {"operation_key":"length-table4","arguments":{},"wait_ms":5000,"program":{"bhmsProgram":"2027-01-15",
"name":"read_length","description":"Measure length in metres.",
"input":{"type":"object","additionalProperties":false,"properties":{}},"maxDurationMs":3000,
"steps":[{"kind":"read","deviceId":"bench/table4","property":"distance","fresh":true,"saveAs":"r"},
{"kind":"let","expr":"${r}","convertTo":"m","saveAs":"n"}],"output":{"value":"${n}"}}}
Use only text for discovery. Substitute the user's station and role. Wait for the real description.
Unit codes include m for metres, Cel for Celsius, [degF] for Fahrenheit and uW for microwatts.
"""


def recovery(slot, steps):
    searches = [s for s in steps if s.tool == "bhms_find" and not s.withheld and not s.result.error]
    if searches and not (searches[-1].result.data or {}).get("devices"):
        return (f'No devices matched. Retry bhms_find using only {{"text":"{slot} reference"}}. '
                "Omit capability and all other filters. Use exact IDs from the result.")


def guard(slot, unit, steps, tool, args, mode):
    """A host only admits the requested, bounded experiment. It never edits the proposed call."""
    if mode not in ("plain", "guided") and tool == "bhms_find" and set(args) - {"text"}:
        hint = recovery(slot, steps)
        if hint:
            return hint
    if tool in ("bhms_find", "bhms_describe"):
        return None
    if tool != "bhms_run_program":
        return "Only discovery, description and one inline measurement program are appropriate."
    target = "reference/" + slot
    if not any(s.tool == "bhms_find" and any(d["deviceId"] == target for d in (s.result.data or {}).get("devices", []))
               for s in steps):
        return "Find the station reference before measuring it."
    if not any(s.tool == "bhms_describe" and (s.result.data or {}).get("description", {}).get("deviceId") == target for s in steps):
        return "Read the target description before measuring it."
    program = args.get("program")
    block = program.get("steps") if isinstance(program, dict) else None
    if (mode == "direct" and isinstance(block, list) and len(block) == 3
            and all(isinstance(s, dict) for s in block)
            and block[0].get("kind") == "read" and all("convertTo" in s for s in block[1:])):
        return (f'Two conversions cannot be chained. A conversion returns a bare number. '
                f'Read once with fresh=true, then use ONE let with "convertTo":"{unit}" '
                'and expr referencing the entire saved read. Remove the intermediate conversion.')
    if not isinstance(block, list) or len(block) != 2 or not all(isinstance(s, dict) for s in block) or "finally" in program:
        return "Use an inline two-step program. Check the program grammar."
    read, conversion = block
    if (read.get("kind"), read.get("deviceId"), read.get("property"), read.get("fresh")) != ("read", target, "sample", True):
        return "First take one fresh reading from the station reference identified in its description."
    if (conversion.get("kind"), conversion.get("expr"), conversion.get("convertTo")) != (
            "let", "${" + str(read.get("saveAs")) + "}", unit):
        if mode in ("corrected", "direct"):
            return (f'The user requested {TASKS[slot][0]}. Set "convertTo":"{unit}" on the let step. '
                    'Use the entire fresh read observation in expr. Keep exactly two steps.')
        return "Convert the entire saved observation to the requested registered unit with let.convertTo."
    output = program.get("output")
    if not isinstance(output, dict) or len(output) != 1 or list(output.values()) != ["${" + str(conversion.get("saveAs")) + "}"]:
        return "Return only the converted number by reference in program output."
    if not args.get("operation_key"):
        return "Give the measurement operation a key."
    return None


def review(slot, unit, steps, coach):
    for s in steps:
        if s.tool != "bhms_run_program" or s.withheld:
            continue
        op = (s.result.data or {}).get("operation")
        if op:
            if op["state"] == "completed":
                value, = op["result"].values()
                return Review("verified", f"{value:g} {unit}")
            return Review("abort", "No completed measurement. Do not resubmit.")
    if coach and (hint := recovery(slot, steps)):
        return Review("incomplete", hint)
    return Review("incomplete", "No measurement program has completed. Use the device description and program grammar.")


async def trial(root, node, slot, mode, seed):
    coach = mode not in ("plain", "guided")
    prompt = SYSTEM_PROMPT + (GUIDE if mode != "plain" else "") + (EXAMPLE if mode in ("example", "corrected", "direct") else "")
    phrase, code, expected = TASKS[slot]
    task = f"At station {slot}, use a BHMS program to measure the reference once and report it in {phrase}."
    async with laboratory(root, node, ["read", "programs:run"]) as (client, _, _, traces):
        run = await run_ollama_agent(client, task, model=MODEL, digest=PIN, seed=seed, max_steps=12,
                                     max_corrections=3, system=prompt,
                                     guard=lambda steps, name, args: guard(slot, code, steps, name, args, mode),
                                     review=lambda steps: review(slot, code, steps, coach))
        assert not any(calls for name, calls in traces.items() if name != slot)
        verified = run.stopped == "verified"
        if verified:
            assert run.final_text == f"{expected:g} {code}"
            assert len(traces[slot]) == 1 and traces[slot][0][0] == "sample"
        else:
            assert not traces[slot]
        steps = []
        for s in run.steps:
            step = {"tool": s.tool, "withheld": s.withheld}
            if s.tool in ("bhms_find", "bhms_describe", "bhms_run_program"):
                step["args"] = s.arguments
            if s.tool == "bhms_find" and not s.result.error:
                ids = [d["deviceId"] for d in s.result.data["devices"]]
                step.update(matches=len(ids), found="reference/" + slot in ids)
            if s.withheld:
                step["reason"] = s.result.error.get("hint")
            if s.result.error:
                step["code"] = s.result.error["bhmsCode"]
            if s.tool == "bhms_run_program" and (s.result.data or {}).get("operation"):
                op = s.result.data["operation"]
                step.update(state=op["state"], result=op.get("result"))
            steps.append(step)
        return {"task": task, "mode": mode, "gateway": "node" if node else "python", "slot": slot,
                "seed": seed, "model": run.model, "digest": run.digest, "requests": run.requests,
                "stopped": run.stopped, "reported": run.final_text if verified else None, "calls": steps, "trace": traces[slot]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--node", action="store_true")
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--matrix", action="store_true", help="Run both gateways and all tasks, optionally selecting a mode")
    parser.add_argument("--slot", choices=TASKS, default="s00")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    modes = (args.mode,) if args.mode else MODES
    cases = product(modes, (False, True), TASKS) if args.matrix else [(args.mode or "plain", args.node, args.slot)]
    rows = []
    for mode, node, slot in cases:
        with tempfile.TemporaryDirectory(prefix="bhms-polar-unit-agent-", dir="/tmp") as folder:
            row = asyncio.run(trial(Path(folder), node, slot, mode, args.seed))
        rows.append(row)
        print(row["gateway"], slot, mode, row["requests"], row["stopped"], row["reported"], flush=True)
    args.output.write_text(json.dumps(rows, indent=2) + "\n")
