"""Run a Guardian rule from a separate SDK-only process against a disposable room."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "sdk/python/src"), str(ROOT / "examples/bhms/qubo_guardian")]

INSTRUCTION = "Alert me when the bag is on the sofa and the door is closed, and still some picks it up"
EVENT = "vision.trigger_fired"
RESPONSE = "Alert me with the before and after frames"


async def operator():
    from bhms.client import Client
    from bhms.protocol.errors import BhmsError
    from bhms.protocol.lookup import LOOKUP_METHOD
    from vision_client import VisionClient, pickup_rule

    url, token = os.environ["ROOM_GATEWAY"], os.environ["ROOM_TOKEN"]
    assert url.startswith("ws://127.0.0.1:")
    async with await Client.connect(url, token=token, strict=True) as client:
        watcher = await VisionClient.discover(client)
        device = watcher.device_id
        spec = pickup_rule(INSTRUCTION, RESPONSE)
        denied = {}
        for name, action, args in (
            ("calibration", "record_door_reference", {"state": "clear"}),
            ("directNotification", "add_rule", {**spec, "action_mode": "direct_notify"}),
        ):
            try:
                await client.actions_invoke(device, action, args, operation_key=secrets.token_hex(16))
            except BhmsError as exc:
                assert exc.bhms_code in {"UNAUTHORIZED", "OUT_OF_RANGE"} and not exc.may_have_acted
                denied[name] = exc.bhms_code
            else:
                raise AssertionError(f"unauthorized operation accepted: {name}")
        start = (await client.events_read(types=[EVENT])).cursor
        invoke, lookup = client.actions_invoke, client.operations_lookup
        calls = []

        async def lose_reply(device_id, action, *args, **kwargs):
            calls.append(action)
            response = await invoke(device_id, action, *args, **kwargs)
            if action == "add_rule":
                assert response.operation.state == "completed"
                raise TimeoutError("simulated loss after admission")
            return response

        async def read_only(*args, **kwargs):
            calls.append(LOOKUP_METHOD)
            return await lookup(*args, **kwargs)

        client.actions_invoke, client.operations_lookup = lose_reply, read_only
        async with await client.subscribe(events={"deviceIds": [device], "types": [EVENT]}) as events:
            rule, rules = await watcher.install(spec)
            assert calls == ["add_rule", LOOKUP_METHOD, "list_rules"]
            assert rules == [rule] and rule["enabled"] and rule["prompts"] == ["a bag", "a sofa"]
            assert not {"torch", "transformers", "guardian_agent", "gpu_vision_engine", "qubo_stream_decoder"} & sys.modules.keys()
            print("ready", flush=True)
            event = (await asyncio.wait_for(anext(events), timeout=20)).params.event
            assert event.type == EVENT and event.device_id == device and event.data["ruleId"] == rule["ruleId"]
            assert not event.data["snapshotPath"]
            jpeg = await watcher.snapshot(event)
            assert calls[-1] == "get_trigger_snapshot"
    # Reopen a fresh client transport to verify the cursor outside the live session.
    async with await Client.connect(url, token=token, strict=True) as replay:
        history = await replay.events_read(after=start, device_id=device, types=[EVENT])
        assert not history.gap and history.events == [event]
        assert not (await replay.events_read(after=event.cursor, types=[EVENT])).events
        assert await VisionClient(replay, device).snapshot(history.events[0]) == jpeg
    print(json.dumps({"device": device, "denied": denied, "calls": calls, "rule": rule["ruleType"], "prompts": rule["prompts"],
                      "snapshotBytes": len(jpeg), "snapshotDigest": event.data["snapshotDigest"],
                      "sameReplaySnapshot": True, "remotePathDisclosed": False,
                      "liveEvents": 1, "matchingReplays": 1, "subscriberLoadedModels": False}), flush=True)


async def experiment(root: Path) -> dict:
    from bhms.runtime.authority import token_digest
    from guardian_agent import QuboGuardianStack
    from qubo_stream_decoder import SimSceneState
    from vision_client import pickup_rule

    token = secrets.token_urlsafe(32)
    spec = pickup_rule(INSTRUCTION, RESPONSE)

    class TestRoom(QuboGuardianStack):
        def _gateway_principals(self):
            roles = super()._gateway_principals()
            roles["room-monitor"] = {
                "tokens": [token_digest(token)],
                "scopes": ["read", "invoke:vision/gpu_watcher/list_rules", "invoke:vision/gpu_watcher/add_rule",
                           "invoke:vision/gpu_watcher/get_trigger_snapshot"],
                "bounds": {"vision/gpu_watcher/add_rule": {
                    k: {"enum": [spec[k]]} for k in ("rule_id", "rule_type", "agent_action", "action_mode")
                }},
            }
            return roles

    scene = SimSceneState(sofa_present=True, door_closed=False, bag_pos=(115, 225))
    stack = TestRoom(root, mode="sim", vision_backend="fast_cv", sim_scene=scene,
                     default_fps=12, auto_handle_triggers_with_claude=True)

    async def negative():
        goal = stack.vision.frames_processed + 6
        async with asyncio.timeout(6):
            while stack.vision.frames_processed < goal:
                await asyncio.sleep(.02)
        assert not stack.received_triggers and not stack.notifier.history

    child = None
    await stack.start()
    try:
        child = await asyncio.create_subprocess_exec(
            sys.executable, str(Path(__file__).resolve()), "--operator", cwd=root, stdout=asyncio.subprocess.PIPE,
            env={"PATH": os.environ["PATH"], "ROOM_GATEWAY": stack.ws_url, "ROOM_TOKEN": token},
        )
        assert await asyncio.wait_for(child.stdout.readline(), 20) == b"ready\n"
        await negative()
        scene.bag_pos, scene.adult_present = (115, 115), True
        await negative()
        scene.bag_pos, scene.adult_present, scene.door_closed = (115, 225), False, True
        await negative()
        scene.bag_pos, scene.adult_present = (115, 115), True
        stdout, _ = await asyncio.wait_for(child.communicate(), 25)
        assert child.returncode == 0
        async with asyncio.timeout(5):
            while not stack.notifier.history:
                await asyncio.sleep(.02)
        assert len(stack.received_triggers) == len(stack.notifier.history) == len(stack.vision.rules) == 1
        assert len(list((root / "alerts").glob("wa-*.json"))) == 1 and stack.llm_calls_total == 0
        output = json.loads(stdout)
        captured = Path(stack.received_triggers[0]["snapshotPath"]).read_bytes()
        assert len(captured) == output["snapshotBytes"]
        assert "sha256:" + hashlib.sha256(captured).hexdigest() == output["snapshotDigest"]
        return {**output, "backend": "fast_cv", "openDoorAlerts": 0, "localNotifications": 1,
                "externalModelCalls": 0, "persistedRules": len(json.loads((root / "rules.json").read_text()))}
    finally:
        if child and child.returncode is None:
            child.kill()
            await child.wait()
        await stack.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--operator", action="store_true")
    cli.add_argument("--report", type=Path)
    args = cli.parse_args()
    if args.operator:
        asyncio.run(operator())
    else:
        for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "TWILIO_AUTH_TOKEN", "WHATSAPP_ACCESS_TOKEN", "ALERT_WEBHOOK_URL"):
            os.environ.pop(name, None)
        with tempfile.TemporaryDirectory() as tmp:
            report = json.dumps(asyncio.run(experiment(Path(tmp))), indent=2)
            print(report)
            if args.report:
                args.report.write_text(report + "\n")
