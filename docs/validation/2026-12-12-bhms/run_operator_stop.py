"""Stop a photometer independently of the agent, while a gateway program is live or suspended."""
import argparse
import asyncio
import json
import secrets
import ssl
from collections import Counter
from pathlib import Path

from bhms.client import Client
from bhms.transport.websocket import connect_websocket
from run_identity_lab import CHANNELS, controller, photometers
from run_program_lab import KEY, PROGRAM, inventory, process


async def operator(root, pin, token, channel):
    peer = next(p for p in json.loads((root / "endpoints.json").read_text())["servers"] if p["id"] == channel)
    assert peer["url"].startswith("wss://127.0.0.1:") and peer["spkiFingerprint"] == pin
    tls = ssl.create_default_context(cafile=root / "ca.pem")
    link = await connect_websocket(peer["url"], ssl=tls, spki_fingerprint=pin, token=token)
    async with await Client.from_transport(link, strict=True) as client:
        assert client.server.principal.id == "operator" and client.server.principal.scopes == ["stop:meter"]
        stop, = (await client.stop("operator paused photometry", device_ids=["meter"], wait_ms=500)).stops
        return stop.outcome


async def joined(client, uid):
    async with asyncio.timeout(8):
        while True:
            op = (await client.operations_get(uid)).operation
            assert op.state in ("accepted", "dispatching", "running"), op
            if op.state == "running" and op.progress.steps_completed == 5:
                return
            await asyncio.sleep(.01)


async def trial(kind, phase, channel):
    token = secrets.token_hex(24)
    async with photometers(operator_token=token) as (root, pin, servers, _, count, peers):
        def exposures():
            return {name: count(name) for name in CHANNELS}

        async def finish(client, bridge):
            reply = await bridge.call("bhms_operation", {"operation_id": uid, "wait_ms": 6500})
            op = reply.data["operation"]
            assert op["state"] in ("failed", "canceled", "completed", "unknown"), op
            before_replay = exposures()
            retried = await bridge.call("bhms_run_program", request)
            assert retried.data["replayed"] and retried.data["operation"]["operationId"] == uid
            assert before_replay == exposures()
            children = (await client.operations_list(parent_operation_id=uid)).operations
            assert all(child.state == "completed" for child in children)
            events = await client.events_read(device_id=channel + "/meter", types=["stop"])
            return {"state": op["state"], "steps": op["progress"]["stepsCompleted"],
                    "error": op.get("error", {}).get("bhmsCode"), "mayHaveActed": op.get("error", {}).get("mayHaveActed"),
                    "replayed": True, "after": exposures(), "children": len(children),
                    "stopHistory": any(item["kind"] == "stop" for item in op["history"]),
                    "stopEvents": [event.data.get("outcome") for event in events.events],
                    "result": op.get("result")}

        if kind == "python":
            async with controller(kind, root, "initial", pin):
                pass
        request = {"program": PROGRAM, "operation_key": KEY, "wait_ms": 0}
        if phase == "prior":
            physical = await operator(root, pin, token, channel)
        async with process(root, kind, pin) as (child, client, bridge):
            assert len(await inventory(bridge)) == 4
            run = await bridge.call("bhms_run_program", request)
            assert not run.is_error, run.summary
            uid = run.data["operation"]["operationId"]
            await joined(client, uid)
            before = exposures()
            assert before == {"dark": 1, "blank": 1, "sample": 0, "control": 0}
            if phase in ("live", "disconnected", "replaced"):
                physical = None
                if phase == "disconnected":
                    await servers[channel].close()
                elif phase == "replaced":
                    servers[channel].events.append("device.replaced", device_id="meter")
                else:
                    physical = await operator(root, pin, token, channel)
                report = await finish(client, bridge)
            else:
                child.kill()
                assert await child.wait() == -9
        if phase in ("down", "prior"):
            if phase == "down":
                physical = await operator(root, pin, token, channel)
            async with process(root, kind, pin) as (_, client, bridge):
                assert len(await inventory(bridge)) == 4
                report = await finish(client, bridge)
        counts = dict(Counter((root / "stops").read_text().splitlines()))
        assert counts == ({} if channel == "dark" else {channel: 1})
        return {"gateway": kind, "phase": phase, "meter": channel, "server": peers[channel],
                "operatorOutcome": physical, "stopHandlers": counts, "before": before, **report}


async def main(output, links):
    async def lab(kind):
        results = []
        cases = ([("disconnected", "dark"), ("replaced", "dark")] if links else
                 [("live", "sample"), ("live", "control"), ("live", "dark"),
                  ("down", "sample"), ("down", "control"), ("down", "dark"), ("prior", "sample")])
        for phase, name in cases:
            record = await trial(kind, phase, name)
            print(kind, phase, name, record["operatorOutcome"], record["state"], record["after"], flush=True)
            results.append(record)
        return results

    rows = await asyncio.gather(lab("python"), lab("node"))
    output.write_text(json.dumps({"simulated": True, "records": rows[0] + rows[1]}, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--links", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.output, args.links))
