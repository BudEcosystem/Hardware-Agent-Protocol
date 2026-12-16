"""Exercise a real event from the local Qubo simulator over a second, read-only gateway."""

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "sdk/python/src"), str(ROOT / "examples/bhms/qubo_guardian")]
for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ALERT_WEBHOOK_URL", "TWILIO_AUTH_TOKEN", "WHATSAPP_ACCESS_TOKEN"):
    os.environ.pop(key, None)

DEVICE = "room/vision/gpu_watcher"
EVENT = "vision.trigger_fired"


class SimulatedLink:
    """Forward only this test's loopback traffic. Break both directions during a pickup."""

    def __init__(self):
        self.available = True
        self.writers = set()
        self.connections = 0
        self.server = None

    async def start(self, url):
        self.port = int(url.removeprefix("ws://127.0.0.1:"))
        self.server = await asyncio.start_server(self.bridge, "127.0.0.1", 0)
        return f"ws://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"

    async def bridge(self, reader, writer):
        if not self.available:
            writer.close()
            return

        async def copy(source, dest):
            try:
                while data := await source.read(65536):
                    dest.write(data)
                    await dest.drain()
            except ConnectionError:
                pass
            finally:
                dest.close()

        self.writers.add(writer)
        try:
            source, dest = await asyncio.open_connection("127.0.0.1", self.port)
            self.writers.add(dest)
            try:
                self.connections += 1
                if self.available:
                    await asyncio.gather(copy(reader, dest), copy(source, writer))
            finally:
                dest.close()
                self.writers.discard(dest)
        finally:
            writer.close()
            self.writers.discard(writer)

    def cut(self):
        self.available = False
        for writer in self.writers:
            writer.close()

    async def close(self):
        self.cut()
        if self.server:
            self.server.close()
            await self.server.wait_closed()


async def demo(work: Path, learned=False, report: Path | None = None, outage=False, pickup_profile="auto",
               smoke=False) -> None:
    from bhms.client import Client
    from bhms.transport.stdio import spawn_stdio
    from guardian_agent import QuboGuardianStack
    from qubo_stream_decoder import SimSceneState

    scene = SimSceneState(sofa_present=True, door_closed=True, bag_pos=(115, 225), adult_present=True)
    stack = QuboGuardianStack(work, mode="sim", sim_scene=scene, vision_backend="auto" if learned else "fast_cv",
                              auto_handle_triggers_with_claude=True, default_fps=6 if learned else 15,
                              pickup_profile=pickup_profile)
    instruction = "Alert me when the bag is on the sofa and the door is closed, and still some picks it up"
    action = "Check the before and after frames and alert me."
    results = {"suite": "smoke" if smoke else "full"}
    link = SimulatedLink()
    checkpoint = "model setup"

    async def wait_frames(n=6):
        goal = stack.vision.frames_processed + n
        # Allow time for n independent evaluations on CPU. Each image still has
        # to meet the watcher's own three-second freshness limit.
        async with asyncio.timeout(4 * n if learned else 8):
            while stack.vision.frames_processed < goal:
                await asyncio.sleep(0.02)
        assert not stack.vision.readiness()["expiredEvaluations"], f"expired frame during {checkpoint}"
        assert not stack.vision.readiness()["observationGaps"], f"interrupted video during {checkpoint}"

    await stack.start()
    try:
        if learned:
            try:
                await stack.compile_natural_language_rule(instruction, action)
            except ValueError as exc:
                assert "Label" in str(exc)
            else:
                raise AssertionError("accepted an uncalibrated door condition")
            assert not stack.vision.rules
            assert stack.vision.detector.loaded and stack.vision.appearance
            results["profileTrials"] = stack.vision.readiness()["profileTrials"]
            # The simulator operator supplies only the two calibration labels. During evaluation
            # the detector receives the JPEG stream and normal PTZ metadata, never scene state.
            checkpoint = "closed label"
            await wait_frames()
            closed = await stack.vision_action("record_door_reference", state="closed")
            assert not closed["ready"]
            checkpoint = "open label"
            scene.door_closed = False
            await wait_frames()
            opened = await stack.vision_action("record_door_reference", state="open")
            assert opened["ready"] and closed["frameSha256"] != opened["frameSha256"]
            scene.door_closed = True
            results["calibration"] = {"open": opened["frameSha256"], "closed": closed["frameSha256"]}
        checkpoint = "subscribe"
        url = await link.start(stack.ws_url) if outage else stack.ws_url
        transport = await spawn_stdio(["node", str(Path(__file__).with_name("serve_vision_gateway.mjs"))],
                                      env={"PATH": os.environ["PATH"], "TEST_SIM_URL": url,
                                           "TEST_SIM_TOKEN": stack.watcher_token})
        async with await Client.from_transport(transport, strict=True) as viewer:
            assert EVENT in (await viewer.devices_describe(DEVICE)).description.events
            before = (await viewer.events_read(types=[EVENT])).cursor
            async with await viewer.subscribe(events={"deviceIds": [DEVICE], "types": [EVENT]}) as sub:
                result = await stack.compile_natural_language_rule(instruction, action)
                rid = result["rule"]["ruleId"]
                async def observe(label, *, door=True, y=225, person=True, light=0.85, expected=None):
                    nonlocal checkpoint
                    checkpoint = label
                    scene.door_closed = door
                    scene.adult_present = person
                    scene.bag_pos = None if y is None else (115, y)
                    scene.ambient_light = light
                    await wait_frames()
                    assert not stack.received_triggers, label
                    assert not (await viewer.events_read(after=before, types=[EVENT])).events
                    if learned and expected:
                        assert stack.vision.readiness()["lastDoorState"] == expected, label
                    results.setdefault("noAlert", []).append(label)

                await observe("resting", expected="closed")
                await observe("open-door lift", door=False, y=115, expected="open")
                if not smoke:
                    await observe("door closes after lift", y=115, expected="closed")
                    await observe("restored on sofa", person=False)
                    await observe("lift without person", y=115, person=False)
                    await observe("returned to sofa")
                    await observe("missing bag", y=None)
                    await observe("reappears held", y=115)
                    await observe("restored before occlusion")
                    await observe("door out of view", door=None, y=115, expected="unknown")
                    if learned:
                        await observe("restored before light change")
                        await observe("unfamiliar light", y=115, light=0.4, expected="unknown")
                await observe("resting before pickup", person=not learned, expected="closed")
                assert stack.vision.rules[rid].pickup.before is not None
                checkpoint = "pickup"
                if not learned:
                    scene.bag_pos = (115, 205)
                    await wait_frames(3)
                if outage:
                    link.cut()
                    async with asyncio.timeout(5):
                        while not any(d.device_id == DEVICE and d.status == "offline"
                                      for d in (await viewer.devices_list()).devices):
                            await asyncio.sleep(0.02)
                started = time.monotonic()
                scene.adult_present = True
                scene.bag_pos = (115, 115)
                if outage:
                    async with asyncio.timeout(8):
                        while not stack.notifier.history:
                            await asyncio.sleep(0.02)
                    # The original local effect occurred while the viewer could not have received it.
                    assert len(stack.received_triggers) == 1
                    assert not (await viewer.events_read(after=before, types=[EVENT])).events
                    restored = time.monotonic()
                    link.available = True
                note = await asyncio.wait_for(anext(sub), 8)
                if outage:
                    results["linkRecoveryMs"] = round((time.monotonic() - restored) * 1000, 1)
                    results["upstreamConnections"] = link.connections
                    assert link.connections >= 2
                results["liftToNotificationMs"] = round((time.monotonic() - started) * 1000, 1)
                assert note.method == "notifications/event"
                live = note.params.event
                assert live.device_id == DEVICE and live.type == EVENT and live.data["ruleId"] == rid
                assert live.data["ruleType"] == "conditional_pickup"
                if learned:
                    results["pipelineDigest"] = live.data["pipelineDigest"]
                    assert results["pipelineDigest"] == result["rule"]["pipelineDigest"]
            async with await viewer.subscribe(events={"after": before, "deviceIds": [DEVICE], "types": [EVENT]}) as sub:
                replay = (await asyncio.wait_for(anext(sub), 4)).params.event
                assert replay == live
            checkpoint = "replay verification"
            await wait_frames()
            page = await viewer.events_read(after=before, device_id=DEVICE, types=[EVENT])
            assert not page.gap and page.events == [live]
            assert not (await viewer.events_read(after=live.cursor, types=[EVENT])).events
            assert len(stack.notifier.history) == 1 and stack.llm_calls_total == 0
            assert len(stack.received_triggers) == 1
            meta = stack.received_triggers[0]["metadata"]
            health = stack.vision.readiness()
            results.update({key: health[key] for key in (
                "cpuAttention", "streamDrops", "observationGaps", "observationInterrupted", "framesReceived",
                "framesCoalesced", "motionSelections", "doorInterruptions", "quietRefreshes")})
            results["framesProcessed"] = stack.vision.frames_processed
            assert not results["observationGaps"] and not results["observationInterrupted"]
            if learned:
                assert meta["models"] == health["activeModels"] and results["pipelineDigest"] == health["pipelineDigest"]
                assert meta["doorEvidence"] == "paired-reference" and meta["masks"]["minPredictedMaskIoU"] >= 0.7
                assert meta["frameAgeMs"] < 3000 and meta["pickupProfile"] == stack.vision.readiness()["pickupProfile"]
                results["expiredEvaluations"] = health["expiredEvaluations"]
                results["expiredReferences"] = health["expiredReferences"]
                assert results["expiredEvaluations"] == results["expiredReferences"] == 0
            results.update({"evidence": meta, "backend": stack.vision.detector.device_used, "events": 1,
                            "matchingReplays": 1, "localNotifications": 1, "externalModelCalls": 0})
            if outage:
                assert any(d.device_id == DEVICE and d.status == "online" for d in (await viewer.devices_list()).devices)
                print("Pickup recorded during outage. The existing subscriber received it on reconnect.")
            if report:
                report.write_text(json.dumps(results, indent=2) + "\n")
            print("Open door produced no alert. Closed-door pickup produced one live alert and one matching replay.")
            print("One local outbox record and zero model API calls.")
    except Exception as exc:
        if report:
            status = stack.vision.readiness()
            # Keep exception messages, user paths and credentials out of saved records.
            results.update({"outcome": "failed", "checkpoint": checkpoint, "errorType": type(exc).__name__,
                            "backend": stack.vision.detector.device_used, "learned": learned,
                            "localNotifications": len(stack.notifier.history), "externalModelCalls": stack.llm_calls_total,
                            "framesProcessed": stack.vision.frames_processed,
                            "diagnostics": {key: status[key] for key in (
                                "references", "cameraFresh", "lastDoorState", "lastDetectorMs",
                                "lastReferenceAgeMs", "expiredReferences", "expiredEvaluations",
                                "cpuAttention", "streamDrops", "observationGaps", "observationInterrupted", "lastGapReason",
                                "pickupProfile", "profileTrials", "detectorLoaded", "segmentationLoaded")}})
            report.write_text(json.dumps(results, indent=2) + "\n")
        raise
    finally:
        await link.close()
        await stack.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--models", type=Path, help="Run real inference offline using the verified models directory")
    cli.add_argument("--outage", action="store_true", help="Disconnect the Node gateway during the pickup")
    cli.add_argument("--pickup-profile", choices=["auto", "full"], default="auto")
    cli.add_argument("--smoke", action="store_true", help="Only test resting, an open-door lift, return and pickup")
    cli.add_argument("--report", type=Path)
    args = cli.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        if args.models:
            os.environ["HF_HUB_OFFLINE"] = "1"
            (Path(tmp) / "models").symlink_to(args.models.resolve(strict=True), target_is_directory=True)
        asyncio.run(demo(Path(tmp), bool(args.models), args.report, args.outage, args.pickup_profile, args.smoke))
