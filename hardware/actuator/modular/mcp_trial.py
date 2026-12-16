"""Exercise the six-axis simulator through the official MCP client and the BHMS agent bridge."""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from device import server_for, server_for_twin
from kit import Layout, ROOT


async def exercise(session, *, synchronized=False):
    async def tool(name, **arguments):
        result = (await session.call_tool(name, arguments)).model_dump(by_alias=True)
        if result.get("isError"):
            raise AssertionError(result["content"][0]["text"])
        return result["structuredContent"]

    found = await tool("bhms_find")
    device_id = found["devices"][0]["deviceId"]
    await tool("bhms_describe", device_id=device_id)

    async def read(prop):
        result = await tool("bhms_read", device_id=device_id, property=prop)
        return result["observation"]

    assembly = (await read("assembly"))["value"]

    async def move(name, args, key):
        result = await tool(
            "bhms_invoke",
            device_id=device_id,
            action=name,
            arguments={"configuration": assembly, **args},
            operation_key=key,
            wait_ms=5000,
        )
        op = result["operation"]
        if op["state"] in ("dispatching", "running", "accepted"):
            op = (await tool("bhms_operation", operation_id=op["operationId"], wait_ms=10000))["operation"]
        assert op["state"] == "completed" and op["leaseId"]
        return op["operationId"]

    approach = {"target": [6, -7, 10, 8, -9, 15]}
    if synchronized:
        approach["synchronized"] = True
    await move("move_to", approach, "approach")
    position = await read("tool_center")
    orientation = await read("flange_quaternion")
    destination = np.array(position["value"]) + [2.0, 0.0, 0.0]
    op = await move(
        "move_flange", {"position_mm": destination.tolist(), "quaternion_wxyz": orientation["value"]}, "probe"
    )
    actual = await read("tool_center")
    error = float(np.linalg.norm(destination - actual["value"]))
    assert actual["evidence"] == "simulated" and error < 0.25
    settled = await tool("bhms_operation", operation_id=op)
    assert settled["operation"]["state"] == "completed"
    return {
        "client": "official MCP SDK over stdio",
        "device_transport": "BHMS Unix socket",
        "assembly": assembly,
        "target_mm": destination.tolist(),
        "observed_mm": actual["value"],
        "position_error_mm": error,
        "evidence": actual["evidence"],
        "lease_acquired_by_bridge": True,
    }


async def run_arm(layout, trial, *, tool_force_n=None, stop_playback=False, inspection_station=None,
                  holding_force_radius_n=0.0, twin=None, stop_settings=None, assembly_scan=None, initial_positions=None):
    with tempfile.TemporaryDirectory() as tmp:
        url = f"unix:{tmp}/arm.sock"
        if twin is None:
            if initial_positions is not None:
                raise ValueError("a retained start pose requires its arm plant")
            server = server_for(layout, Path(tmp) / "state", tool_force_n=tool_force_n, stop_playback=stop_playback,
                                inspection_station=inspection_station, holding_force_radius_n=holding_force_radius_n, stop_settings=stop_settings, assembly_scan=assembly_scan)
        else:
            if twin.layout.identity != layout.identity:
                raise ValueError("MCP plant and layout identities differ")
            server = server_for_twin(twin, Path(tmp) / "state", stop_playback=stop_playback,
                                     inspection_station=inspection_station, stop_settings=stop_settings, assembly_scan=assembly_scan, initial_positions=initial_positions)
        await server.listen(url)
        try:
            bridge = StdioServerParameters(
                command=sys.executable,
                args=["-m", "bhms", "mcp", url],
                env={k: os.environ[k] for k in ("PATH", "PYTHONPATH", "VIRTUAL_ENV") if k in os.environ},
            )
            async with stdio_client(bridge) as (reader, writer), ClientSession(reader, writer) as session:
                await session.initialize()
                return await trial(session)
        finally:
            await server.close()


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run_arm(Layout.read(ROOT / "layouts/six-axis.json"), exercise)), indent=2))
