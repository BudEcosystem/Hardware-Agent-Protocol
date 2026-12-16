"""Exercise the built Node bridge against the independent Python agent profile and a simulated device."""
import argparse
import asyncio
import os
import secrets
import shlex
import sys
import tempfile
from pathlib import Path

from bhms.client import Client
from bhms.conformance.targets import AGENT_BUDGET
from bhms.runtime.authority import Policy, token_digest
from bhms.testing.conformance_device import build


async def main(output):
    token = secrets.token_hex(32)
    # The same principal and budget used by the built-in agent-bridge test target.
    policy = Policy({"token": {"tokens": [token_digest(token)], "scopes": ["admin"], "budgets": [AGENT_BUDGET]}})
    server, _ = build(memory=True, policy=policy)
    try:
        listener = await server.listen("ws://127.0.0.1:0")
        url = f"ws://127.0.0.1:{listener.address[1]}"
        # Exercise the optional inspection branch in agent.find-no-match on a disposable registry.
        async with await Client.connect(url, token=token, strict=True) as client:
            await client.programs_register({
                "bhmsProgram": "2027-01-15", "name": "baseline", "description": "Read axis position",
                "input": {"type": "object", "properties": {}, "additionalProperties": False},
                "maxDurationMs": 2000, "steps": [{"kind": "read", "deviceId": "axis-1", "property": "position",
                                                  "fresh": True, "saveAs": "position"}]})
        env = {**os.environ, "BHMS_FIXTURE_URL": url, "BHMS_TOKEN": token}
        command = ["node", str(Path(__file__).resolve().with_name("fixture_ts_agent.mjs"))]
        with tempfile.TemporaryDirectory() as root:
            tools = Path(root) / "functions.json"
            with tools.open("wb") as dest:
                adapter = await asyncio.create_subprocess_exec(*command, "--definitions", stdout=dest, env=env)
                if await adapter.wait():
                    raise RuntimeError("could not get Node function definitions")
            runner = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "bhms", "conformance", "mcp:" + shlex.join(command), "--device", url,
                "--function-tools", str(tools), "-p", "agent", "--strict", "--seed", "7", "--allow-effects",
                "--simulated", "--json", output, env=env)
            return await runner.wait()
    finally:
        await server.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    raise SystemExit(asyncio.run(main(parser.parse_args().output)))
