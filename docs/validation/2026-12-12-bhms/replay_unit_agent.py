"""Replay local model proposals on both simulated gateways without inference."""
import asyncio
import json
import tempfile
from contextlib import aclosing
from pathlib import Path

from bhms.bridges import AgentBridge
from bhms.bridges.ollama_tools import OllamaStep
from run_unit_agent import TASKS, guard, review
from run_unit_lab import laboratory


async def replay(folder, row, node):
    slot, mode = row["slot"], row["mode"]
    _, unit, expected = TASKS[slot]
    coach = mode not in ("plain", "guided")
    steps = []
    rejected_chains = 0
    async with laboratory(folder, node, ["read", "programs:run"]) as (client, _, _, traces), aclosing(AgentBridge(client)) as bridge:
        for call in row["calls"]:
            name = call["tool"]
            args = call.get("args", {})
            reason = guard(slot, unit, steps, name, args, mode)
            assert bool(reason) == call["withheld"], call
            if reason:
                assert call["code"] == "PRECONDITION_FAILED" and call.get("reason", reason) == reason
                # Check the protocol separately without running a withheld proposal.
                if name == "bhms_run_program" and isinstance(args.get("program"), dict):
                    program = args["program"]
                    block = program.get("steps", [])
                    if len(block) == 3 and all("convertTo" in s for s in block[1:]):
                        check = await client.programs_validate(program)
                        assert not check.valid, program
                        rejected_chains += 1
                continue
            assert name in ("bhms_find", "bhms_describe", "bhms_run_program")
            result = await bridge.call(name, args)
            steps.append(OllamaStep(name, args, result))
            assert (result.error or {}).get("bhmsCode") == call.get("code")
            if "matches" in call:
                ids = [d["deviceId"] for d in result.data["devices"]]
                assert (len(ids), "reference/" + slot in ids) == (call["matches"], call["found"])
            if "result" in call:
                op = result.data["operation"]
                assert op["state"] == "completed" and op["result"] == call["result"]
        decision = review(slot, unit, steps, coach)
        if row["stopped"] == "verified":
            assert decision.verdict == "verified" and decision.text == row["reported"] == f"{expected:g} {unit}"
        else:
            assert decision.verdict == "incomplete" and row["reported"] is None
        assert traces[slot] == row["trace"] and not any(calls for s, calls in traces.items() if s != slot)
    return rejected_chains


async def main():
    for name in ("unit-agent-pilot", "unit-agent"):
        rows = json.loads(Path(__file__).with_name(name + ".json").read_text())
        for node in (False, True):
            count = 0
            for row in rows:
                with tempfile.TemporaryDirectory(prefix="bhms-polar-replay-", dir="/tmp") as folder:
                    count += await replay(Path(folder), row, node)
            print(name, "node" if node else "python", len(rows), "trials matched,", count,
                  "two-conversion proposals also failed validation", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
