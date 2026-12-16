"""Kill a scripted agent and its gateway mid-experiment. Recover with only the agent journal and fresh credentials."""
import argparse
import asyncio
import json
import os
import secrets
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from bhms.bridges import AgentBridge, OperationJournal
from bhms.client import Client
from bhms.protocol.lookup import LOOKUP_METHOD
from run_program_lab import CHANNELS, PROGRAM, SCOPES, controller, gateway_process, photometers


async def run_agent(path, resume):
    port, token = json.loads(sys.stdin.readline())
    async with await Client.connect(f"ws://127.0.0.1:{port}", token=token, strict=True) as client:
        assert client.server.principal.id == "agent" and set(client.server.principal.scopes) == set(SCOPES)
        journal = OperationJournal(path) if resume else OperationJournal.create(path, client)
        bridge = AgentBridge(client, operation_journal=journal)
        calls = []
        send = client.session.request

        async def trace(method, *args, **kw):
            calls.append(method)
            return await send(method, *args, **kw)

        client.session.request = trace
        try:
            if resume:
                [key] = journal.keys()
            else:
                key = secrets.token_hex(20)
            request = {"program": PROGRAM, "operation_key": key, "wait_ms": 7000}
            print("ready", flush=True)
            result = await bridge.call("bhms_run_program", request)
            assert resume, "the original agent received a reply before termination"
            assert not result.is_error and result.data["replayed"], result.summary
            op = result.data["operation"]
            assert op["state"] == "completed" and op["result"] == CHANNELS, op
            conflict = await bridge.call("bhms_run_program", {**request, "program": {**PROGRAM, "name": "changed"}})
            assert conflict.error["bhmsCode"] == "KEY_CONFLICT", conflict
            assert calls.count(LOOKUP_METHOD) == 1 and set(calls) <= {LOOKUP_METHOD, "operations/wait"}, calls
            print(json.dumps({"id": op["operationId"], "replayed": result.data["replayed"],
                              "lookupRequests": calls.count(LOOKUP_METHOD), "newRuns": calls.count("programs/run"),
                              "changedPlan": conflict.error["bhmsCode"], "lux": op["result"]}), flush=True)
        finally:
            await bridge.aclose()


@asynccontextmanager
async def agent(path, port, token, language, resume=False):
    command = (sys.executable, __file__) if language == "python" else ("node", str(Path(__file__).with_name("recover_agent.mjs")))
    config = [port, token] if language == "python" else [port, token, PROGRAM, SCOPES]
    child = await asyncio.create_subprocess_exec(
        *command, "--resume" if resume else "--start", str(path),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        env={"PATH": os.environ["PATH"], "PYTHONPATH": os.environ["PYTHONPATH"]})
    try:
        child.stdin.write((json.dumps(config) + "\n").encode())
        await child.stdin.drain()
        child.stdin.close()
        assert await asyncio.wait_for(child.stdout.readline(), 12) == b"ready\n"
        yield child
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()


async def kill(proc):
    proc.kill()
    assert await asyncio.wait_for(proc.wait(), 5) == -9


async def trial(kind, start="python", resume="python"):
    async with photometers() as (root, pin, servers, node, count, implementations):
        if kind == "python":
            async with controller("python", root, "initial", pin):
                pass
        path = root / "agent.sqlite"
        async with gateway_process(root, kind, pin) as (gateway, port, token):
            async with await Client.connect(f"ws://127.0.0.1:{port}", token=token, strict=True) as observer:
                async with agent(path, port, token, start) as original:
                    journal = OperationJournal(path)
                    async with asyncio.timeout(10):
                        while True:
                            keys = journal.keys()
                            if keys:
                                [key] = keys
                                op = await observer.operations_lookup(key)
                                if op and op.progress.steps_completed == 5:
                                    break
                            await asyncio.sleep(.01)
                    assert op.state == "running"
                    await kill(original)
                    assert not await original.stdout.read()
                    await kill(gateway)
        before = {name: count(name) for name in CHANNELS}
        assert before == {"dark": 1, "blank": 1, "sample": 0, "control": 0}
        assert token.encode() not in path.read_bytes()
        async with gateway_process(root, kind, pin) as (_, port, fresh_token):
            assert token != fresh_token
            async with agent(path, port, fresh_token, resume, resume=True) as fresh:
                result = json.loads(await asyncio.wait_for(fresh.stdout.readline(), 12))
                assert await asyncio.wait_for(fresh.wait(), 5) == 0
                assert result.pop("id") == op.operation_id
                assert result["lux"] == CHANNELS
                assert fresh_token.encode() not in path.read_bytes()
        after = {name: count(name) for name in CHANNELS}
        assert after == dict.fromkeys(CHANNELS, 1)
        return {"meters": implementations, "beforeKill": before, "afterRecovery": after, "sameOperation": True,
                "credentialRotated": True, **result}


async def main(path, matrix):
    languages = ("python", "node")
    report = {}
    for kind in languages:
        if not matrix:
            report[kind] = await trial(kind)
            continue
        report[kind] = {}
        for start in languages:
            for resume in languages:
                print(f"gateway {kind}, caller {start} -> {resume}", flush=True)
                result = await trial(kind, start, resume)
                assert result == report[kind].get("python-python", result)
                report[kind][f"{start}-{resume}"] = result
    assert report["python"] == report["node"]
    path.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--matrix", action="store_true", help="exercise both caller SDKs in both orders on each gateway")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--start", action="store_true")
    mode.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    asyncio.run(run_agent(args.path, args.resume) if args.start or args.resume else main(args.path, args.matrix))
