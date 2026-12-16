"""Kill each gateway before and after the reference readings join in a four-meter measurement."""
import argparse
import asyncio
import json
import os
import re
import secrets
import sys
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

from bhms import token_digest
from bhms.bridges import AgentBridge
from bhms.client import Client
from bhms.gateway import Gateway, load_config
from bhms.protocol.canonical import digest
from run_identity_lab import CHANNELS, controller, photometers


def acquire(channel):
    device = channel + "/meter"
    return [{"kind": "invoke", "deviceId": device, "action": "expose", "arguments": {}},
            {"kind": "read", "deviceId": device, "property": "illuminance", "fresh": True,
             "timeoutMs": 2000, "saveAs": channel}]


PROGRAM = {
    "bhmsProgram": "2027-01-15", "name": "photometry", "description": "Measure transmission with an independent control",
    "input": {"type": "object", "properties": {}, "additionalProperties": False},
    "maxDurationMs": 30000, "resumable": True,
    "steps": [
        # Make the interval between both exposures and a durable join observable to the harness.
        {"kind": "parallel", "branches": [acquire("dark") + [{"kind": "sleep", "durationMs": 900}], acquire("blank")]},
        {"kind": "sleep", "durationMs": 1500},
        {"kind": "assert", "predicate": {"left": "${blank.value}", "op": "gt", "right": "${dark.value}"},
         "message": "There is no reference signal"},
        {"kind": "parallel", "branches": [acquire("sample"), acquire("control")]},
    ],
    "output": {name: "${" + name + ".value}" for name in CHANNELS},
}
SCOPES = ["read", "programs:run:" + digest(PROGRAM)]
KEY = "optical-run"


async def serve(root):
    # Only the parent sees this disposable credential, over the subprocess pipe.
    token = secrets.token_hex(24)
    config = replace(load_config(root / "gateway.toml"),
                     principals={"agent": {"tokens": [token_digest(token)], "scopes": SCOPES}})
    async with Gateway(config) as gateway:
        listener = await gateway.listen("ws://127.0.0.1:0")
        print(json.dumps([listener.address[1], token]), flush=True)
        while line := await asyncio.to_thread(sys.stdin.readline):
            operation_id = line.strip()
            async with asyncio.timeout(5):
                while True:
                    raw = gateway.store.meta_get("prog-ckpt:" + operation_id)
                    if raw and {"dark", "blank"} <= json.loads(raw)["variables"].keys():
                        # A committed WAL row can be visible while its group sync is still in flight.
                        await gateway.store.wait_synced(gateway.store.commit_seq)
                        print("checkpoint", flush=True)
                        break
                    await asyncio.sleep(.005)


@asynccontextmanager
async def gateway_process(root, kind, pin):
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": os.environ["PYTHONPATH"], "BHMS_STATE_DIR": str(root / "state")}
    if kind == "node":
        env.update(TEST_LAB_DIR=str(root), TEST_PIN=pin, TEST_PROGRAM=digest(PROGRAM))
        command = ["node", str(Path(__file__).with_name("serve_program_lab.mjs"))]
    else:
        command = [sys.executable, __file__, "--serve", str(root)]
    child = await asyncio.create_subprocess_exec(
        *command, env=env,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
    )
    try:
        port, token = json.loads(await asyncio.wait_for(child.stdout.readline(), 15))
        yield child, port, token
    finally:
        child.stdin.close()
        try:
            await asyncio.wait_for(child.wait(), 10)
        except TimeoutError:
            child.kill()
            await child.wait()
            raise


@asynccontextmanager
async def process(root, kind, pin):
    async with gateway_process(root, kind, pin) as (child, port, token):
        async with await Client.connect(f"ws://127.0.0.1:{port}", token=token, strict=True) as client:
            assert client.server.principal.id == "agent" and set(client.server.principal.scopes) == set(SCOPES)
            bridge = AgentBridge(client)
            try:
                yield child, client, bridge
            finally:
                await bridge.aclose()


async def inventory(bridge):
    result = await bridge.call("bhms_find", {})
    assert not result.is_error
    return sorted(d["deviceId"] for d in result.data["devices"] if d["status"] == "online")


async def trial(kind, incident):
    replace_sample = incident == "sampleReplaced"
    before_join = incident == "beforeJoin"
    blocked = replace_sample or before_join
    async with photometers() as (root, pin, servers, node, count, implementations):
        def exposures():
            return {name: count(name) for name in CHANNELS}

        if kind == "python":
            async with controller("python", root, "initial", pin):
                pass
        request = {"program": PROGRAM, "operation_key": KEY, "wait_ms": 0}
        async with process(root, kind, pin) as (child, client, bridge):
            assert len(await inventory(bridge)) == 4
            checked = await client.programs_validate(PROGRAM, arguments={})
            assert checked.valid and checked.digest == digest(PROGRAM), checked
            assert not (await client.programs_validate({**PROGRAM, "name": "different"})).valid
            direct = await bridge.call("bhms_invoke", {"device_id": "dark/meter", "action": "expose",
                                                       "arguments": {}, "operation_key": "outside-program"})
            assert direct.is_error and direct.error["bhmsCode"] == "UNAUTHORIZED", direct
            assert not any(exposures().values())
            initial = await bridge.call("bhms_run_program", request)
            assert not initial.is_error, initial.summary
            uid = initial.data["operation"]["operationId"]
            if kind == "node" or before_join:
                async with asyncio.timeout(8):
                    while True:
                        current = (await client.operations_get(uid)).operation
                        # waitMs=0 can return the last durable state before the first dispatch barrier.
                        assert current.state in {"accepted", "dispatching", "running"}, current
                        if current.state == "running" and current.progress.steps_completed == (4 if before_join else 5):
                            break
                        await asyncio.sleep(.005)
            else:
                child.stdin.write((uid + "\n").encode())
                await child.stdin.drain()
                assert await asyncio.wait_for(child.stdout.readline(), 8) == b"checkpoint\n"
            child.kill()
            assert await child.wait() == -9
            before = exposures()
            assert before == {"dark": 1, "blank": 1, "sample": 0, "control": 0}
        if replace_sample:
            node.stdin.write(b"swap\n")
            await node.stdin.drain()
            assert await asyncio.wait_for(node.stdout.readline(), 5) == b"replaced\n"
        async with process(root, kind, pin) as (child, client, bridge):
            visible = await inventory(bridge)
            assert len(visible) == (3 if replace_sample else 4), visible
            reply = await bridge.call("bhms_operation", {"operation_id": uid, "wait_ms": 7000})
            assert reply.data and "operation" in reply.data, reply.summary
            op = reply.data["operation"]
            assert op["state"] == ("failed" if blocked else "completed"), op
            replay = await bridge.call("bhms_run_program", request)
            assert replay.data and replay.data["replayed"] and replay.data["operation"]["operationId"] == uid, replay
            children = (await client.operations_list(parent_operation_id=uid)).operations
            assert all(c.state == "completed" for c in children)
            after = exposures()
            assert after == (before if blocked else {name: 1 for name in CHANNELS}), after
            assert len(children) == sum(after.values())
            finished = op["progress"]["stepsCompleted"]
            assert finished == (4 if before_join else 5 if replace_sample else 11), op
            report = {"meters": implementations, "beforeKill": before, "afterReplay": after, "state": op["state"],
                      "sameKeyReplayed": True, "completedChildren": len(children), "completedSteps": finished,
                      "online": visible,
                      "directCall": direct.error["bhmsCode"], "grant": "reviewed program only"}
            if blocked:
                assert op["error"]["mayHaveActed"] is True and op["error"]["bhmsCode"] == "INTERNAL"
                # Either reference can finish first. A started pause has not completed before the join.
                last = re.search(r"\bstepIndex (\d+)\b", op["error"]["hint"])
                assert last and int(last[1]) in ({2, 5} if before_join else {3}), op["error"]
                report.update(failure=op["error"]["bhmsCode"], mayHaveActed=op["error"]["mayHaveActed"])
            else:
                values = op["result"]
                assert values == CHANNELS
                span = values["blank"] - values["dark"]
                ratios = {k: (values[k] - values["dark"]) / span for k in ("sample", "control")}
                assert ratios == {"sample": .625, "control": .25}
                report.update(lux=values, transmission=ratios)
        assert child.returncode == 0
        return report


async def main(path, kind):
    report = {"experiment": "simulated photometry",
              "coordinator": "Python gateway" if kind == "python" else "TypeScript gateway",
              "transport": "pinned WSS upstream", "incident": "SIGKILL after parallel reference acquisitions",
              **{name: await trial(kind, name) for name in ("unchanged", "sampleReplaced", "beforeJoin")}}
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--gateway", choices=["python", "node"], default="python")
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    asyncio.run(serve(args.path) if args.serve else main(args.path, args.gateway))
