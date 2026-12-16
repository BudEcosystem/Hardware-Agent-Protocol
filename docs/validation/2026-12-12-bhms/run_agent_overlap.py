"""Pause each caller between local reservation and wire dispatch while another process tries the same key."""
import asyncio
import os
import tempfile
from pathlib import Path

from bhms import Policy
from bhms.bridges import AgentBridge, OperationJournal
from bhms.client import Client
from bhms.protocol.lookup import LOOKUP_METHOD
from bhms.testing.conformance_device import build


async def overlap(client, sim, child, journal):
    bridge = AgentBridge(client, operation_journal=journal)
    send = client.session.request
    calls = []

    async def signal(value):
        child.stdin.write((value + "\n").encode())
        await child.stdin.drain()

    async def receive():
        line = await child.stdout.readline()
        assert line, "Node exited before the handoff"
        return line.decode().strip()

    async def intercept(method, params, **kwargs):
        calls.append(method)
        if method == "actions/invoke":
            assert params["operationKey"] == "python" and journal.keys() == ["python"]
            await signal("reserved")
            assert await receive() == "checked" and sim.pulses == 0
        return await send(method, params, **kwargs)

    client.session.request = intercept

    async def call(key, count=2):
        return await bridge.call("bhms_invoke", {"device_id": "axis-1", "action": "pulse", "arguments": {"count": count},
                                                 "operation_key": key, "deadline_ms": 5000})

    try:
        first = await call("python")
        assert not first.is_error and not first.data["replayed"] and sim.pulses == 2, first
        await signal("complete")
        assert await receive() == first.data["operation"]["operationId"]
        assert await receive() == "reserved" and journal.keys() == ["python", "node"]
        miss = await call("node")
        assert miss.error["bhmsCode"] == "STALE" and miss.error["mayHaveActed"]
        assert (await call("node", 3)).error["bhmsCode"] == "KEY_CONFLICT"
        assert sim.pulses == 2 and calls.count(LOOKUP_METHOD) == 1
        await signal("send")
        child.stdin.close()
        other_id = await receive()
        assert await child.wait() == 0
        replay = await call("node")
        assert not replay.is_error and replay.data["replayed"]
        assert replay.data["operation"]["operationId"] == other_id != first.data["operation"]["operationId"]
        assert calls.count("actions/invoke") == 1 and calls.count(LOOKUP_METHOD) == 2
        assert sim.pulses == 4
        print("2 caller orders, 2 uncertain misses, 2 conflicts, 2 recovered IDs, 2 submits, 4 pulses")
    finally:
        await bridge.aclose()


async def main(root):
    policy = Policy({"agent": {"uids": [os.getuid()], "scopes": ["read", "invoke:axis-1/pulse"]}}, trust_same_uid=False)
    server, sim = build(state_dir=str(root / "device"), policy=policy)
    url = f"unix:{root}/device.sock"
    path = root / "agent.sqlite"
    async with server:
        await server.listen(url)
        async with await Client.connect(url, strict=True) as client:
            assert client.server.principal.id == "agent"
            journal = OperationJournal.create(path, client)
            child = await asyncio.create_subprocess_exec(
                "node", str(Path(__file__).with_name("overlap_agent.mjs")), url, str(path),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, env={"PATH": os.environ["PATH"]})
            try:
                async with asyncio.timeout(20):
                    await overlap(client, sim, child, journal)
            finally:
                child.stdin.close()
                if child.returncode is None:
                    child.kill()
                    await child.wait()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="bhms-overlap-") as tmp:
        asyncio.run(main(Path(tmp)))
