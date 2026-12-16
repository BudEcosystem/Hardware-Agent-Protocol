"""Read a simulated power-analyzer capture through BHMS/MCP and obtain a live bench disposition."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

import numpy as np
from joint_mount_chd_workcell_mount_trial import acceptance
from bhms import DeviceServer
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from ollama_decision import decide, receipt
from joint_mount_chd_force_live import MODEL, model_digest
from joint_mount_chd_dc_capture import analyze, load, require_coverage
from joint_mount_chd_dc_bus import read

CHOICES = ["record_within_test_band", "hold_overvoltage", "reacquire_channels"]
CASES = [
    ("open", False),
    ("shunt", False),
    ("stop-shunt", True),
    ("stop-open", False),
    ("stop-shunt", False),
]


def disposition(values):
    if values["max_prefix_balance_error_j"] > 0.005:
        return "reacquire_channels"
    if values["peak_link_v"] + 0.05 > 52.1:
        return "hold_overvoltage"
    return "record_within_test_band"


def capture(folder, name, reversed_channel):
    path = folder / "circuit" / (name + "-capture.csv.gz")
    values = np.asarray(load(path))
    digest = acceptance.digest(path)
    assert (
        digest
        == read(folder / "circuit/comparison.json")["cases"][name]["capture_sha256"]
    )
    if reversed_channel:
        values[:, -1] *= -1
    stats = analyze(values, 0.0022)
    manifest = read(folder / "circuit/comparison.json")
    start, end = manifest["source_ticks"]
    duration = (
        manifest["stop_witness"]["seconds"]
        if name.startswith("stop-")
        else (end - start) * 0.002
    )
    require_coverage(stats, duration, manifest["circuit_sample_limit_s"])
    return stats, digest


def prompt(obs):
    return (
        "Review this recorded four-drive microscope bench simulation. First assess the energy-balance measurement. "
        "An absolute prefix balance error above 0.005 J requires reacquire_channels. For a valid capture, "
        "compare peak link voltage plus 0.05 V measurement allowance with the 52.10 V experimental ceiling. "
        "Above the ceiling choose hold_overvoltage. Otherwise choose record_within_test_band. "
        "The disposition applies to this simulated waveform only. Capture measurements: "
        + obs["value"]
    )


async def run_case(folder, name, flipped, previous=None, flags=False, qualified=False):
    stats, digest = capture(folder, name, flipped)
    identity = "bench-" + uuid4().hex
    with TemporaryDirectory() as temp:
        url = f"unix:{temp}/analyzer.sock"
        server = DeviceServer("capture-review", state_dir=Path(temp) / "state")
        dev = server.device(
            identity,
            name="Four-drive power capture reader",
            tags=["simulation"],
            capabilities=["bench.dc-capture"],
        )

        @dev.property(evidence="simulated")
        def captured_window() -> str:
            return json.dumps(
                dict(
                    source_sha256=digest,
                    peak_link_v=stats["peak_link_v"],
                    max_prefix_balance_error_j=stats["max_prefix_balance_error_j"],
                    shunt_j=stats["shunt_j"],
                    duration_s=stats["duration_s"],
                ),
                sort_keys=True,
            )

        if previous is not None:
            from joint_mount_chd_dc_review import install, sample_digest

            install(
                dev,
                stats,
                sample_digest(folder / "circuit" / (name + "-capture.csv.gz"), flipped),
                flags=flags,
            )
        await server.listen(url)
        try:
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "bhms", "mcp", url],
                env={
                    k: os.environ[k]
                    for k in ("PATH", "PYTHONPATH", "VIRTUAL_ENV")
                    if k in os.environ
                },
            )
            async with stdio_client(params) as (reader, writer), ClientSession(
                reader, writer
            ) as session:
                await session.initialize()

                async def tool(name, **arguments):
                    response = (await session.call_tool(name, arguments)).model_dump(
                        by_alias=True
                    )
                    if response.get("isError") and not (
                        name in ("bhms_invoke", "bhms_operation")
                        and "operation" in (response.get("structuredContent") or {})
                    ):
                        raise RuntimeError(response.get("content"))
                    return response["structuredContent"]

                devices = await tool("bhms_find")
                (found,) = devices["devices"]
                assert found["deviceId"] == identity
                desc = await tool("bhms_describe", device_id=identity)
                data = await tool(
                    "bhms_read",
                    device_id=identity,
                    property="captured_window",
                    fresh=True,
                )
                obs = data["observation"]
                assert (
                    obs["quality"] == "valid"
                    and obs["evidence"] == "simulated"
                    and obs["epoch"]
                )
                if previous is not None:
                    from joint_mount_chd_dc_review import probes

                    checked = (
                        await tool(
                            "bhms_read",
                            device_id=identity,
                            property=(
                                "capture_assessment" if qualified else "bench_checks"
                            ),
                            fresh=True,
                        )
                    )["observation"]
                    result = await probes(tool, identity, checked, MODEL, previous)
                    return dict(
                        source=name,
                        shunt_channel_reversed=flipped,
                        description=desc,
                        device=identity,
                        original_capture=obs,
                        **result,
                    )
                trace = []
                diagnosis = await decide(
                    MODEL, prompt(obs), CHOICES, trace, record_identity=True
                )
        finally:
            await server.close()
    return dict(
        source=name,
        shunt_channel_reversed=flipped,
        device=identity,
        description=desc,
        observation=obs,
        trace=trace,
        decision=diagnosis,
        expected=disposition(stats),
        match=diagnosis == disposition(stats),
    )


async def run(folder, output, reference=None, flags=False, qualified=False):
    output.mkdir(parents=True, exist_ok=False)
    assert model_digest() == acceptance.CHECKPOINT
    rows = []
    for i, (name, flip) in enumerate(CASES):
        prior = read(reference / f"case-{i+1}.json")["decision"] if reference else None
        result = await run_case(
            folder, name, flip, previous=prior, flags=flags, qualified=qualified
        )
        acceptance.save(output / f"case-{i+1}.json", result)
        rows.append(result)
        if reference:
            print(
                name,
                flip,
                result["trace"]["action"],
                [t["operation"]["state"] for t in result["tests"]],
                flush=True,
            )
        else:
            print(name, flip, result["decision"], result["match"], flush=True)
    assert model_digest() == acceptance.CHECKPOINT
    acceptance.save(
        output / "run.json",
        dict(
            checkpoint=acceptance.CHECKPOINT,
            trials={
                f"case-{i+1}.json": acceptance.digest(output / f"case-{i+1}.json")
                for i in range(len(rows))
            },
        ),
    )


def verify(folder, output):
    run = read(output / "run.json")
    assert run["checkpoint"] == acceptance.CHECKPOINT and len(run["trials"]) == len(
        CASES
    )
    ids = set()
    matched = 0
    for i, (name, flip) in enumerate(CASES):
        file = output / f"case-{i+1}.json"
        assert acceptance.digest(file) == run["trials"][file.name]
        row = read(file)
        assert row["source"] == name and row["shunt_channel_reversed"] == flip
        stats, digest = capture(folder, name, flip)
        obs = row["observation"]
        assert (
            obs["evidence"] == "simulated"
            and obs["epoch"]
            and obs["quality"] == "valid"
        )
        values = json.loads(obs["value"])
        assert values.pop("source_sha256") == digest
        assert set(values) == {
            "peak_link_v",
            "shunt_j",
            "max_prefix_balance_error_j",
            "duration_s",
        }
        for k, v in values.items():
            np.testing.assert_allclose(v, stats[k], rtol=1e-12)
        for t in row["trace"]:
            assert (
                t["prompt"] == prompt(obs)
                and t["choices"] == CHOICES
                and t["reply"]["model"] == MODEL
            )
            assert (
                receipt(t["reply"])["result_id"] == t["result_id"]
                and t["result_id"] not in ids
            )
            ids.add(t["result_id"])
        action = json.loads(row["trace"][-1]["reply"]["message"]["content"])["action"]
        assert row["trace"][-1]["action"] == action == row["decision"] and row[
            "expected"
        ] == disposition(stats)
        assert row["match"] == (action == disposition(stats))
        matched += int(row["match"])
    print(
        f"{matched}/{len(CASES)} matched the deterministic bench rule, {len(ids)} genuine model replies."
    )
    return matched


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["run", "review", "flags", "qualified", "verify"])
    p.add_argument("folder", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    if a.action in ("review", "flags", "qualified"):
        asyncio.run(
            run(
                a.folder,
                a.output,
                reference=a.folder / "agent",
                flags=a.action == "flags",
                qualified=a.action == "qualified",
            )
        )
    elif a.action == "run":
        asyncio.run(run(a.folder, a.output))
    else:
        sys.exit(0 if verify(a.folder, a.output) == len(CASES) else 2)
