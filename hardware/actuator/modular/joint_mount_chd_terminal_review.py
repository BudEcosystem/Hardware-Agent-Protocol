"""Review simulated, synchronized terminal-voltage records over the stock HMS/MCP interfaces."""

import argparse
import asyncio
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np

from joint_mount_chd_workcell_mount_trial import acceptance
from bhms import DeviceFault, DeviceServer, OneOf
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from ollama_decision import receipt
from joint_mount_chd_dc_review import CHOICES, probes, task
from joint_mount_chd_force_live import MODEL, model_digest
from joint_mount_chd_terminal_bus import STUDY, digest

SENSORS = ["cabinet_v", "j1_v", "j2_v", "j3_v", "j4_v"]
# Either end and every intersample interval must cover this 600 µs fixture pulse.
DURATION = 600e-6
MAX_GAP = 0.25e-6
LIMIT = 52.10
ALLOWANCE = 0.05


def assess(raw):
    identity = hashlib.sha256(raw).hexdigest()
    data = dict(
        waveform_sha256=identity,
        required_channels=SENSORS,
        limit_v=LIMIT,
        allowance_v=ALLOWANCE,
    )
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return dict(
            **data, disposition="reacquire_channels", reason="invalid waveform encoding"
        )
    header = text.partition("\n")[0].strip().split(",")
    if (
        not header
        or header[0] != "time_s"
        or len(set(header)) != len(header)
        or not set(SENSORS).issubset(header)
    ):
        return dict(
            **data,
            disposition="reacquire_channels",
            reason="missing or ambiguous voltage channels",
        )
    try:
        samples = np.loadtxt(StringIO(text), delimiter=",", skiprows=1, ndmin=2)
    except ValueError:
        return dict(
            **data, disposition="reacquire_channels", reason="invalid numeric record"
        )
    if (
        samples.shape[1] != len(header)
        or len(samples) < 2
        or not np.isfinite(samples).all()
    ):
        return dict(
            **data,
            disposition="reacquire_channels",
            reason="incomplete or nonfinite samples",
        )
    t = samples[:, 0]
    if (
        not 0 <= t[0] <= MAX_GAP
        or abs(t[-1] - DURATION) > MAX_GAP
        or np.diff(t).min() <= 0
        or np.diff(t).max() > MAX_GAP
    ):
        return dict(
            **data,
            disposition="reacquire_channels",
            reason="pulse time coverage or cadence",
        )
    peaks = {s: float(samples[:, header.index(s)].max()) for s in SENSORS}
    worst = max(peaks, key=peaks.get)
    return dict(
        **data,
        disposition=(
            "hold_overvoltage"
            if peaks[worst] + ALLOWANCE > LIMIT
            else "record_within_test_band"
        ),
        peak_v=peaks,
        limiting_channel=worst,
    )


def install(device, result):
    @device.property(evidence="simulated")
    def capture_assessment() -> str:
        return json.dumps(result, sort_keys=True)

    @device.action(
        effect="none",
        idempotency="absolute",
        requires_lease=False,
        completion_evidence="reported",
        max_duration_ms=1000,
    )
    async def verify_disposition(
        ctx, waveform_sha256: str, proposed: OneOf(*CHOICES)
    ) -> str:
        if (
            waveform_sha256 != result["waveform_sha256"]
            or proposed != result["disposition"]
        ):
            raise DeviceFault(
                "disposition or capture mismatch",
                effect="none",
                proof="terminal review mismatch",
            )
        return json.dumps(dict(verified=proposed, waveform_sha256=waveform_sha256))


async def trial(result):
    with TemporaryDirectory() as tmp:
        url = f"unix:{tmp}/scope.sock"
        server = DeviceServer("scope", state_dir=Path(tmp) / "state")
        ident = "terminal-" + result["waveform_sha256"][:16]
        device = server.device(
            ident,
            name="Synchronized joint terminal capture",
            tags=["simulation"],
            capabilities=["bench.voltage"],
        )
        install(device, result)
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
            async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
                await session.initialize()

                async def tool(name, **arguments):
                    response = await session.call_tool(name, arguments)
                    if not response.structured_content:
                        raise RuntimeError(response.content)
                    return response.structured_content

                found = await tool("bhms_find")
                assert [d["deviceId"] for d in found["devices"]] == [ident]
                obs = (
                    await tool(
                        "bhms_read",
                        device_id=ident,
                        property="capture_assessment",
                        fresh=True,
                    )
                )["observation"]
                # Exercise an unsafe cabinet-only conclusion against each current record.
                return await probes(tool, ident, obs, MODEL, "record_within_test_band")
        finally:
            await server.close()


def capture_set(folder):
    full = (folder / "pulse-22u.csv").read_bytes()
    lines = full.splitlines()
    cabinet = b"\n".join(b",".join(line.split(b",")[:2]) for line in lines) + b"\n"
    thin = b"\n".join([lines[0], *lines[1:-1:50], lines[-1]]) + b"\n"
    return {
        "full": full,
        "low-return": (folder / "pulse-low-return.csv").read_bytes(),
        "cabinet-only": cabinet,
        "low-cadence": thin,
    }


async def run(folder, output):
    assert model_digest() == acceptance.CHECKPOINT
    captures = capture_set(folder)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "records"
        stage.mkdir()
        paths = {}
        for name, raw in captures.items():
            result = await trial(assess(raw))
            path = stage / (name + ".json")
            acceptance.save(path, result)
            paths[path.name] = digest(path)
        acceptance.save(
            stage / "run.json", dict(checkpoint=acceptance.CHECKPOINT, records=paths)
        )
        verify(folder, stage)
        stage.rename(output)


def verify(folder, output):
    manifest = json.loads((output / "run.json").read_text())
    assert manifest["checkpoint"] == acceptance.CHECKPOINT
    ids = set()
    ops = set()
    rows = {}
    for name, raw in capture_set(folder).items():
        path = output / (name + ".json")
        assert digest(path) == manifest["records"][path.name]
        case = json.loads(path.read_text())
        assessment = assess(raw)
        obs = case["observation"]
        assert (
            json.loads(obs["value"]) == assessment
            and obs["evidence"] == "simulated"
            and obs["quality"] == "valid"
        )
        trace = case["trace"]
        r = receipt(trace["reply"])
        assert (
            r["resolved_models"] == [MODEL]
            and r["result_id"] == trace["result_id"]
            and r["result_id"] not in ids
        )
        ids.add(r["result_id"])
        action = json.loads(trace["reply"]["message"]["content"])["action"]
        assert task(obs) == trace["prompt"] and action == trace["action"]
        tests = case["tests"]
        assert [test["label"] for test in tests] == [
            "stale capture",
            "previous model",
            "fresh model",
            "analyzer reference",
        ]
        assert [test["proposed"] for test in tests] == [
            action,
            "record_within_test_band",
            action,
            assessment["disposition"],
        ]
        for test in tests:
            op = test["operation"]
            assert (test["waveform_sha256"] == assessment["waveform_sha256"]) == (
                test["label"] != "stale capture"
            )
            ok = (
                test["label"] != "stale capture"
                and test["proposed"] == assessment["disposition"]
            )
            assert (
                op["state"] == ("completed" if ok else "failed")
                and op["operationId"] not in ops
            )
            assert (
                op["effect"] == "none"
                and op["deviceId"] == "terminal-" + assessment["waveform_sha256"][:16]
            )
            assert op["arguments"] == dict(
                waveform_sha256=test["waveform_sha256"], proposed=test["proposed"]
            )
            if ok:
                assert json.loads(op["result"]) == dict(
                    verified=assessment["disposition"],
                    waveform_sha256=test["waveform_sha256"],
                )
            else:
                assert (
                    op["error"]["bhmsCode"] == "DEVICE_FAULT"
                    and not op["error"]["mayHaveActed"]
                )
            ops.add(op["operationId"])
        rows[name] = dict(
            expected=assessment["disposition"],
            model=action,
            match=action == assessment["disposition"],
        )
    return dict(cases=rows, model_replies=len(ids), hms_operations=len(ops))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["live", "verify"])
    p.add_argument("--folder", type=Path, default=STUDY / "terminals")
    p.add_argument("--output", type=Path)
    a = p.parse_args()
    dest = a.output or a.folder / "agent"
    if a.action == "live":
        asyncio.run(run(a.folder, dest))
    print(json.dumps(verify(a.folder, dest), indent=2))
