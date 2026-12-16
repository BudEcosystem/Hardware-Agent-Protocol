"""Inject bad instrument observations behind a disposable WebSocket gateway."""
import argparse
import asyncio
import hashlib
import json
import tempfile
from pathlib import Path

from bhms.bridges import AgentBridge
from bhms.client import Client
from examples.bhms.hifi_lab.focus_experiment import measure
from examples.bhms.hifi_lab.hifi_cell import HiFiLabCell, TOK_AGENT


# The position faults occur on the first readback, after the origin and one actual move.
CASES = (
    ("unknown-output", "smu", "output_enabled", {"quality": "unknown", "value": None}),
    ("missing-echo", "smu", "output_enabled", {"challenge": None}),
    ("invalid-resistance", "smu", "resistance_ohm", {"quality": "invalid", "value": None}),
    ("wrong-unit", "smu", "resistance_ohm", {"unit": "V"}),
    ("old-temperature", "thermal", "temperature_c", {"ageMs": 5000}),
    ("unbounded-temperature", "thermal", "temperature_c", {"acquiredAt": None, "ageMs": None}),
    ("commanded-encoder", "lab", "z_um", {"evidence": "commanded"}),
    ("stale-encoder", "lab", "z_um", {"quality": "stale"}),
    ("repeated-sequence", "lab", "z_um", {"sequence": 1}),
    ("producer-restart", "lab", "z_um", {"epoch": "restarted"}),
    ("unrelated-echo", "lab", "z_um", {"challenge": "other"}),
)


async def trial(cell, fault, namespace, prop, patch):
    server = getattr(cell, namespace + "_srv")
    read = server.observations.read
    seen = []
    moves = int(prop == "z_um")

    async def instrument(device, name, **kwargs):
        obs = await read(device, name, **kwargs)
        if name != prop:
            return obs
        assert kwargs.get("challenge") and kwargs["challenge"] == obs["challenge"]
        seen.append(obs)
        if len(seen) != moves + 1:
            return obs
        if fault == "missing-echo":
            return {k: v for k, v in obs.items() if k != "challenge"}
        if fault == "repeated-sequence":
            return {**obs, "sequence": seen[0]["sequence"]}
        return {**obs, **patch}

    server.observations.read = instrument
    async with await Client.connect(cell.ws_url, token=TOK_AGENT, strict=True) as client:
        bridge = AgentBridge(client, session_lease_tool=True)
        try:
            await measure(bridge)
        except RuntimeError as exc:
            reason = "read-refused" if "echo" in fault else "unconfirmed"
            assert str(exc).startswith("bhms_read refused" if reason == "read-refused" else "Unconfirmed "), exc
        else:
            raise AssertionError(f"accepted {fault}")
        finally:
            await bridge.aclose()
        assert len(seen) == moves + 1
        operations = [op async for op in client.iter_operations() if op.kind == "action"]
        assert [(op.action, op.state) for op in operations] == [("move_stage", "completed")] * moves
        assert not (await client.leases_list()).leases
        return dict(fault=fault, property=prop, stopped=reason, moves=len(operations), exposures=0, activeLeases=0)


async def main(output):
    cases = []
    for case in CASES:
        with tempfile.TemporaryDirectory(prefix="bhms-read-") as directory:
            async with HiFiLabCell(Path(directory), include_subprocesses=False) as cell:
                cases.append(await trial(cell, *case))
                print(cases[-1])
    output.write_text(json.dumps(cases, indent=2) + "\n")


def summarize(focus, managed, output):
    runs = json.loads(focus.read_text()) + [json.loads(managed.read_text())]
    summary = []
    for run in runs:
        hashes = [s["sha256"] for s in run["samples"]]
        assert run["focus_um"] == run["fixture_plane_um"] and run["restored_um"] == 0
        assert len(hashes) == len(set(hashes)) == 34
        assert run["challengedReads"] == run["trace"].count("bhms_read") == 40
        fields = ("devices", "fixture_plane_um", "focus_um", "restored_um", "observationEvidence",
                  "challengedReads", "tool_calls", "uniqueCommands", "matchingLiveFrames", "lostReplies")
        row = {k: run[k] for k in fields if k in run}
        row.update(exposures=len(hashes), sequenceDigest=hashlib.sha256("".join(hashes).encode("ascii")).hexdigest())
        summary.append(row)
    output.write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("faults", type=Path)
    parser.add_argument("--summarize", type=Path, nargs=3, metavar=("FOCUS", "MANAGED", "OUTPUT"))
    args = parser.parse_args()
    asyncio.run(main(args.faults))
    if args.summarize:
        summarize(*args.summarize)
