"""A tool-only scripted agent characterizes a simulated printed resistor and locates its focal plane.

Run with python -m examples.bhms.hifi_lab.focus_experiment. Only the fixture sets or reads the
hidden focal plane. The controller receives public BHMS tool results and scores the returned PNGs.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import math
import secrets
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from bhms.bridges.core import AgentBridge
from bhms.client import Client
from examples.bhms.hifi_lab.hifi_cell import TOK_AGENT, HiFiLabCell


async def measure(bridge: AgentBridge) -> dict[str, Any]:
    trace: list[str] = []
    run_id = secrets.token_hex(12)

    async def call(name: str, **args: Any) -> Any:
        trace.append(name)
        if name == "bhms_invoke" and not args.get("dry_run"):
            args["operation_key"] = f"focus-{run_id}-{len(trace)}"
        reply = await bridge.call(name, args)
        if "operation_key" in args:
            error = reply.error or {}
            op = (reply.data or {}).get("operation", {})
            # A timeout can lose both the acknowledgement and the operation id.
            # Recover the submitted sample once, without dispatching another exposure or move.
            if (error.get("mayHaveActed") and error.get("bhmsCode") in ("DEADLINE_EXCEEDED", "DEVICE_UNAVAILABLE")
                    or op.get("state") == "unknown"):
                known = op.get("operationId") or error.get("operationId")
                selector = {"operation_id": known} if known else {"operation_key": args["operation_key"]}
                trace.append("bhms_operation")
                reply = await bridge.call("bhms_operation", {**selector, "wait_ms": 5000})
                op = (reply.data or {}).get("operation", {})
            if not reply.is_error and (op.get("kind") != "action" or op.get("operationKey") != args["operation_key"]
                                       or op.get("deviceId") != args["device_id"] or op.get("action") != args["action"]
                                       or op.get("arguments") != args["arguments"]):
                raise RuntimeError("The journal entry does not identify this sample. Stop sampling.")
        if reply.is_error:
            raise RuntimeError(f"{name} refused or failed: {reply.summary}")
        if "operation" in reply.data and reply.data["operation"]["state"] != "completed":
            raise RuntimeError(f"Unsettled operation in {name}. Stop sampling.")
        return reply

    devices = (await call("bhms_find")).data["devices"]

    def unique(capability: str) -> str:
        ids = [d["deviceId"] for d in devices if capability in d["capabilities"] and "simulator" in d["tags"]]
        if len(ids) != 1:
            raise RuntimeError(f"Expected one {capability}, found {len(ids)}")
        return ids[0]

    scope = unique("io.bhms.microscope.v1")
    meter = unique("io.bhms.smu.v1")
    thermal = unique("io.bhms.thermal.v1")
    desc = (await call("bhms_describe", device_id=scope)).data["description"]
    stage = desc["actions"]["move_stage"]
    bounds = stage["input"]["properties"]["z_um"]
    if bounds["x-bhms-unit"] != "um":
        raise RuntimeError("Unknown travel unit")

    units = {"output_enabled": None, "resistance_ohm": "Ohm", "temperature_c": "Cel", "z_um": "um"}
    epochs: dict[str, str] = {}
    sequences: dict[tuple[str, str], int] = {}
    max_age_ms = 1000

    def finite(value: Any) -> bool:
        return type(value) in (float, int) and math.isfinite(value)

    async def read(device: str, prop: str) -> Any:
        nonce = secrets.token_hex(16)
        reply = await call("bhms_read", device_id=device, property=prop, fresh=True,
                           challenge=nonce, max_age_ms=max_age_ms)
        obs = reply.data["observation"]
        value, age = obs.get("value"), obs.get("ageMs")
        epoch, sequence = obs.get("epoch"), obs.get("sequence")
        valid_value = type(value) is bool if prop == "output_enabled" else finite(value)
        if (obs.get("quality") != "valid" or obs.get("evidence") != "simulated"
                or obs.get("challenge") != nonce or obs.get("unit") != units[prop]
                or not valid_value or not obs.get("acquiredAt") or not finite(age) or not 0 <= age <= max_age_ms
                or not epoch or epochs.get(device, epoch) != epoch
                or type(sequence) is not int or sequence <= sequences.get((device, prop), -1)):
            raise RuntimeError(f"Unconfirmed {device}.{prop}. Stop sampling.")
        epochs[device], sequences[device, prop] = epoch, sequence
        return value

    # A read-only inspection must leave the simulated output disabled.
    if await read(meter, "output_enabled"):
        raise RuntimeError("Unexpected active output")
    resistance = await read(meter, "resistance_ohm")
    if await read(meter, "output_enabled"):
        raise RuntimeError("A passive read changed output state")
    temperature = await read(thermal, "temperature_c")
    samples: list[dict[str, Any]] = []

    async def move(z: float) -> None:
        if not bounds["minimum"] <= z <= bounds["maximum"]:
            raise RuntimeError("Requested position outside advertised travel")
        reply = await call("bhms_invoke", device_id=scope, action="move_stage", arguments={"z_um": z})
        if reply.data["operation"]["result"]["target_reached"] is not True or abs(await read(scope, "z_um") - z) > 0.15:
            raise RuntimeError("Stage did not settle at the commanded position")

    async def sample(z: float) -> float:
        await move(z)
        reply = await call("bhms_invoke", device_id=scope, action="snap", arguments={})
        result = reply.data["operation"]["result"]
        if not finite(result["stage_z_um"]) or abs(result["stage_z_um"] - z) > 0.15 or len(reply.images) != 1:
            raise RuntimeError(f"Exposure mismatch at {z} um, stage {result['stage_z_um']}, images {len(reply.images)}, bytes {result['byteLength']}")
        raw = base64.b64decode(reply.images[0][0], validate=True)
        digest = hashlib.sha256(raw).hexdigest()
        if any(s["sha256"] == digest for s in samples):
            raise RuntimeError("Repeated camera bytes. Cannot verify a fresh exposure.")
        with Image.open(io.BytesIO(raw)) as frame:
            gy, gx = np.gradient(np.asarray(frame.convert("L"), dtype=np.float64))
            score = float(np.mean(gx**2 + gy**2))
        samples.append({"z_um": z, "score": round(score, 5), "sha256": digest})
        return score

    await call("bhms_lease", operation="acquire", resources=desc["resources"], ttl_ms=30000)
    try:
        origin = await read(scope, "z_um")
        await call("bhms_invoke", device_id=scope, action="move_stage", arguments={"z_um": origin}, dry_run=True)
        center = origin
        for step, radius in [(10, 6), (2, 5), (0.5, 4)]:
            positions = [center + step * i for i in range(-radius, radius + 1)]
            scores = [await sample(z) for z in positions]
            best = int(np.argmax(scores))
            if best in (0, len(scores) - 1):
                raise RuntimeError("No bracketed peak. No focus claim.")
            center = positions[best]
        check = await sample(center)
        if check < max(s["score"] for s in samples) * 0.85:
            raise RuntimeError("Independent repeat did not confirm image contrast")
        await move(origin)
    finally:
        await call("bhms_lease", operation="release")
    return {"devices": sorted(d["deviceId"] for d in devices), "focus_um": center, "restored_um": origin,
            "temperature_c": temperature, "resistance_ohm": resistance, "samples": samples,
            "observationEvidence": "simulated", "challengedReads": trace.count("bhms_read"),
            "tool_calls": len(trace), "trace": trace}


async def simulate(work_dir: Path, plane_um: float, *, full_cell: bool = True) -> dict[str, Any]:
    async with HiFiLabCell(work_dir, include_subprocesses=full_cell) as cell:
        cell.microscope.z_true_um = plane_um
        async with await Client.connect(cell.ws_url, token=TOK_AGENT) as agent:
            bridge = AgentBridge(agent, session_lease_tool=True)
            try:
                result = await measure(bridge)
            finally:
                await bridge.aclose()
            result["fixture_plane_um"] = plane_um
            result["absolute_error_um"] = abs(result["focus_um"] - plane_um)
            result["verified"] = (result["absolute_error_um"] <= 1.0
                                  and len(result["devices"]) >= (9 if full_cell else 6)
                                  and abs(cell.microscope.stage.position_um()[2] - result["restored_um"]) <= 0.15)
            return result


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="bhms-focus-") as tmp:
        report = asyncio.run(simulate(Path(tmp), 36.5))
    print(json.dumps(report, indent=2))
    if not report["verified"]:
        raise SystemExit(1)
