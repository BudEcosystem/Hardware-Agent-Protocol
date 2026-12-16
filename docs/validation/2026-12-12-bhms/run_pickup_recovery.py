"""Interrupt an SDK-only pickup agent after local alert delivery and before its event commit."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

from run_remote_vision import INSTRUCTION, RESPONSE


async def agent(state: Path, resume: bool, prepare: bool, interrupt_rule: bool):
    from bhms.client import Client
    from bhms.protocol.lookup import LOOKUP_METHOD
    from pickup_monitor import PickupMonitor

    url, token, planning = json.loads(sys.stdin.readline())
    assert url.startswith("ws://127.0.0.1:")
    async with await Client.connect(url, token=token, strict=True) as client:
        assert client.server.principal.id == "pickup-agent"
        calls = []
        send = client.session.request

        async def trace(method, params, **opts):
            calls.append(params["action"] if method == "actions/invoke" else method)
            return await send(method, params, **opts)

        client.session.request = trace
        pin = planning.get("pin")
        if prepare:
            if planning:
                from vision_client import VisionClient
                from vision_research import plan_models

                watcher = await VisionClient.discover(client)
                if planning.get("survey"):
                    from pickup_survey import survey_pickup

                    result = await survey_pickup(watcher, INSTRUCTION, [(-480, 0), (0, 0)],
                                                 research=planning["research"], max_download_bytes=planning["budget"])
                    assert result["selected"] == [0, 0] and len(result["views"]) == 3
                    assert calls.count("pan_tilt_move") == 2 and calls.count("scan_latest_frame") == 3
                    assert calls.count("leases/acquire") == calls.count("leases/release") == 1
                    result["moves"] = calls.count("pan_tilt_move")
                    result["scans"] = calls.count("scan_latest_frame")
                    result["leases"] = calls.count("leases/acquire")
                    pin = result["pipelineDigest"]
                    report = result.pop("plan")
                    (state.parent / "survey.json").write_text(json.dumps(result))
                else:
                    plan = await plan_models(watcher, instruction=INSTRUCTION, online=planning["research"],
                                             max_download_bytes=planning["budget"])
                    if not plan.task:
                        raise RuntimeError(f"no eligible pipeline: {plan.report['candidates']}")
                    ready = await plan.activate(watcher)
                    pin, report = plan.digest, plan.report
                    assert ready["pipelineDigest"] == pin and not ready["pickupConfigured"]
                assert not {"torch", "transformers", "gpu_vision_engine", "guardian_agent"} & sys.modules.keys()
                (state.parent / "plan.json").write_text(json.dumps(report))
            try:
                await PickupMonitor.install(client, state, INSTRUCTION, notifier_id="notify/whatsapp",
                                            expected_pipeline=pin)
            except ValueError as exc:
                assert "Label" in str(exc)
            else:
                raise AssertionError("watcher accepted an uncalibrated pickup rule")
            assert calls.count("list_vision_models") == calls.count("prepare_vision") == 1
            assert "add_rule" not in calls and not state.exists()
            print("ready", flush=True)
            return
        monitor = (PickupMonitor(client, state) if resume else
                   await PickupMonitor.install(client, state, INSTRUCTION, notifier_id="notify/whatsapp",
                                               expected_pipeline=pin, expected_view_id=planning.get("view")))
        assert not {"torch", "transformers", "gpu_vision_engine", "guardian_agent"} & sys.modules.keys()
        print("ready", flush=True)
        reports = []

        async def record(info, jpeg):
            if jpeg:
                info["digest"] = "sha256:" + hashlib.sha256(jpeg).hexdigest()
            reports.append(info)
            if not resume:
                if info.get("coverage"):
                    # A gap can arrive before the expected alert, including during the lift.
                    print(json.dumps({"coverage": info["coverage"], "reason": info.get("reason") or info["type"]}), flush=True)
                    return
                assert not info["redelivered"] and not info["replayed"]
                assert calls.count("add_rule") == calls.count("send_alert") == 1
                assert info["status"] == "delivered_to_outbox" and info["evidence"] == "verified_bytes"
                print(json.dumps(info), flush=True)
                await asyncio.Event().wait()  # parent kills us before cursor acknowledgement

        count = await monitor.run(record, follow=not resume)
        assert resume and count == (5 if interrupt_rule else 3), (count, reports)
        assert reports[0]["redelivered"] and reports[0]["replayed"] and reports[0]["evidence"] == "unavailable"
        assert reports[1]["coverage"] == "interrupted" and reports[2]["manualTest"]
        if interrupt_rule:
            assert [r["change"] for r in reports[3:]] == ["disabled", "enabled"]
            assert [r["coverage"] for r in reports[3:]] == ["interrupted", "verify_feed"]
            assert not {"set_rule_enabled", "remove_rule"} & set(calls)
        assert await monitor.run(record, follow=False) == 0
        assert calls.count(LOOKUP_METHOD) == 1 and "send_alert" not in calls and "add_rule" not in calls
        print(json.dumps({"reports": reports, "lookups": calls.count(LOOKUP_METHOD),
                          "newAlerts": calls.count("send_alert"), "newRules": calls.count("add_rule")}), flush=True)


@asynccontextmanager
async def child(root, url, token, resume=False, prepare=False, interrupt_rule=False, planning=None):
    mode = "--prepare" if prepare else "--resume" if resume else "--start"
    proc = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).resolve()), mode, str(root / "agent"),
        *(["--interrupt-rule"] if interrupt_rule else []),
        env={k: os.environ[k] for k in ("PATH", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE") if k in os.environ},
        cwd=root, stdout=asyncio.subprocess.PIPE, stdin=asyncio.subprocess.PIPE)
    try:
        proc.stdin.write((json.dumps([url, token, planning or {}]) + "\n").encode())
        await proc.stdin.drain()
        proc.stdin.close()
        if await asyncio.wait_for(proc.stdout.readline(), 300 if prepare else 20) != b"ready\n":
            raise RuntimeError(f"pickup agent exited before {mode} completed")
        yield proc
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


def trace_restart(stack, rule_id, trace):
    """Observe the simulation without recording image bytes, credentials or message content."""
    start = time.monotonic()

    def mark(stage, **data):
        trace.append({"ms": round((time.monotonic() - start) * 1000, 1), "stage": stage, **data})

    vision = stack.vision
    original = vision.evaluate_frame

    async def evaluate(jpeg_bytes, metadata=None, **options):
        result = await original(jpeg_bytes, metadata, **options)
        state = vision.readiness()
        tracker = vision.rules[rule_id].pickup
        mark("frame", index=metadata["frameIndex"], ageMs=round((time.time() - metadata["decodedAt"]) * 1000, 1),
             door=state["lastDoorState"], resting=tracker.resting, armed=tracker.before is not None,
             lifting=tracker.lifting, triggers=vision.triggers_fired, drops=state["streamDrops"],
             expired=state["expiredEvaluations"], gaps=state["observationGaps"],
             labels=[d.label for d in vision.latest_detections])
        return result

    def observe(stage):
        def listener(event, _):
            if event["type"].startswith("vision."):
                mark(stage, event=event["type"])
        return listener

    vision.evaluate_frame = evaluate
    vision.server.events.listen(observe("watcher"))
    stack.gateway.events.listen(observe("gateway"))
    return mark


async def experiment(root, learned=False, interrupt_rule=False, planning=None, restart_room=False,
                     trace=None, interrupt_coverage=False, brief=False):
    from bhms import BhmsError, Policy, token_digest
    from bhms.client import Client
    from guardian_agent import QuboGuardianStack
    from qubo_stream_decoder import SimSceneState
    from vision_client import pickup_rule

    survey = bool(planning and planning.get("survey"))
    token = secrets.token_urlsafe(32)
    spec = pickup_rule(INSTRUCTION, RESPONSE)

    class Room(QuboGuardianStack):
        def _gateway_principals(self):
            actors = super()._gateway_principals()
            actors["pickup-agent"] = {
                "tokens": [token_digest(token)],
                "scopes": ["read", "invoke:vision/gpu_watcher/list_rules", "invoke:vision/gpu_watcher/add_rule",
                           "invoke:vision/gpu_watcher/get_trigger_snapshot", "invoke:notify/whatsapp/send_alert"],
                "bounds": {
                    "vision/gpu_watcher/add_rule": {
                        "create_only": {"enum": [True]},
                        **{k: {"enum": [spec[k]]} for k in ("rule_id", "rule_type", "agent_action", "action_mode")},
                    },
                    "notify/whatsapp/send_alert": {"rule_id": {"enum": [spec["rule_id"]]}, "severity": {"enum": ["warning"]}},
                },
            }
            if learned:
                actors["pickup-agent"]["scopes"].extend(["invoke:vision/gpu_watcher/list_vision_models",
                                                         "invoke:vision/gpu_watcher/prepare_vision"])
            if survey:
                agent = actors["pickup-agent"]
                agent["scopes"].extend(["lease", "stop:qubo/cam360", "invoke:qubo/cam360/pan_tilt_move",
                                        "invoke:vision/gpu_watcher/scan_latest_frame"])
                agent["bounds"]["qubo/cam360/pan_tilt_move"] = {"x": {"enum": [-480, 0, 700]}, "y": {"enum": [0]}}
            return actors

    scene = SimSceneState(sofa_present=True, door_closed=True, adult_present=True, bag_pos=(115, 225),
                          pan_deg=700 if survey else 0)
    stack = Room(root, mode="sim", vision_backend="auto" if learned else "fast_cv", sim_scene=scene,
                 default_fps=6 if learned else 12, allow_model_downloads=bool(planning and planning["budget"]),
                 auto_handle_triggers_with_claude=False)
    if planning:
        stack.vision.store.hub_cache = root / "empty-hub"
    await stack.start()

    expected_gaps = 0

    async def quiet(receipts=0):
        goal = stack.vision.frames_processed + 6
        async with asyncio.timeout(24 if learned else 6):
            while stack.vision.frames_processed < goal:
                await asyncio.sleep(.02)
        assert not stack.received_triggers and len(stack.notifier.history) == receipts
        health = stack.vision.readiness()
        assert not health["expiredEvaluations"] and health["observationGaps"] == expected_gaps, health

    try:
        measurements = {}
        view = None
        pin = None
        if learned:
            existing = {f for f in (root / "models").glob("*/*") if f.is_file()}
            try:
                async with child(root, stack.ws_url, token, prepare=True, planning=planning) as loader:
                    assert await asyncio.wait_for(loader.wait(), 5) == 0
            except (RuntimeError, TimeoutError):
                print(json.dumps({"profileTrials": stack.vision.readiness()["profileTrials"],
                                  "rules": len(stack.vision.rules), "alerts": len(stack.notifier.history)}),
                      file=sys.stderr)
                raise
            assert stack.vision.detector.loaded and stack.vision.appearance and not stack.vision.rules
            if planning:
                from vision_models import revisions
                report = json.loads((root / "plan.json").read_text())
                [choice] = [c for c in report["candidates"] if c["task"] == report["selected"]]
                active = stack.vision.readiness()
                assert active["activeModels"] == revisions(report["selected"])
                pin = choice["digest"]
                assert active["pipelineDigest"] == pin
                files = [f for f in (root / "models").glob("*/*") if f.is_file() and f not in existing]
                assert sum(f.stat().st_size for f in files) == choice["downloadBytes"]
                measurements.update(plan=report, activatedModels=active["activeModels"],
                                    newFiles=len(files), newBytes=sum(f.stat().st_size for f in files))
            options = {}
            if survey:
                from qubo_stream_decoder import render_sim_room_jpeg

                found = json.loads((root / "survey.json").read_text())
                assert found["origin"] == [700, 0] and found["finalPosition"] == [0, 0]
                assert found["pipelineDigest"] == pin and found["models"] == active["activeModels"]
                view = found["finalViewId"]
                assert view == stack.camera.view_id == found["views"][-1]["viewId"]
                assert len({r["viewId"] for r in found["views"]}) == 3
                assert not (await stack._agent_client.leases_list()).leases
                for row, x in zip(found["views"], (700, -480, 0), strict=True):
                    image = render_sim_room_jpeg(SimSceneState(sofa_present=True, door_closed=True, adult_present=True,
                                                              bag_pos=(115, 225), pan_deg=x))[0]
                    assert row["position"] == [x, 0]
                    assert row["frameDigest"] == "sha256:" + hashlib.sha256(image).hexdigest()
                measurements["survey"] = found
                options["expected_view_id"] = view
            await quiet()
            closed = await stack.vision_action("record_door_reference", state="closed", **options)
            scene.door_closed = False
            await quiet()
            opened = await stack.vision_action("record_door_reference", state="open", **options)
            assert not closed["ready"] and opened["ready"] and closed["frameSha256"] != opened["frameSha256"]
            measurements["operatorLabels"] = 2
            measurements["modelSetupViaBhms"] = True
            scene.door_closed = True
        async with child(root, stack.ws_url, token, planning={"pin": pin, "view": view}) as initial:
            if survey:
                assert stack.vision.rules[spec["rule_id"]].camera_view_id == view
            await quiet()
            scene.bag_pos, scene.door_closed = (115, 115), False
            await quiet()
            if learned:
                assert stack.vision.readiness()["lastDoorState"] == "open"
            scene.bag_pos, scene.adult_present, scene.door_closed = (115, 225), not learned, True
            await quiet()
            tracker = stack.vision.rules[spec["rule_id"]].pickup
            assert tracker.before is not None
            if brief:
                # Start the simulated lift during a periodic detector call.
                # The separate SDK client receives no timing or scene inputs.
                producer = stack.camera._decoder
                async with asyncio.timeout(10):
                    while not stack.vision._infer_lock.locked():
                        await asyncio.sleep(.003)
                assert tracker.before is not None and not tracker.lifting
                previous = stack.vision.readiness()
                first = producer.frames_decoded + 1
            start = time.monotonic()
            scene.bag_pos, scene.adult_present = (115, 115), True
            if brief:
                async with asyncio.timeout(3):
                    while producer.frames_decoded < first + 1:
                        await asyncio.sleep(.003)
                last = producer.frames_decoded
                scene.bag_pos, scene.adult_present = (115, 225), False
                assert last == first + 1
                measurements.update(liftFrames=last - first + 1, duringRefresh=True,
                                    liftEndedMs=round((time.monotonic() - start) * 1000, 1))
            line = await asyncio.wait_for(initial.stdout.readline(), 15)
            assert line, "pickup agent exited before reporting the lift"
            original = json.loads(line)
            if original.get("coverage"):
                h = stack.vision.readiness()
                print(json.dumps({"gapDuringLift": original, "expired": h["expiredEvaluations"],
                                  "lastDetectorMs": h["lastDetectorMs"], "profileTrials": h["profileTrials"],
                                  "alerts": len(stack.notifier.history), **measurements}), file=sys.stderr)
                raise AssertionError(f"coverage interrupted before pickup receipt: {original}")
            assert len(stack.notifier.history) == 1 and stack.notifier.history[0]["alertId"] == original["alertId"]
            assert stack.vision.triggers[0]["snapshotDigest"] == original["digest"]
            if learned:
                meta = stack.vision.triggers[0]["metadata"]
                health = stack.vision.readiness()
                if brief:
                    measurements.update(yieldedRefreshes=health["yieldedRefreshes"] - previous["yieldedRefreshes"],
                                        liftSelections=health["motionSelections"] - previous["motionSelections"])
                    assert measurements["liftSelections"] == 2
                assert meta["doorEvidence"] == "paired-reference" and meta["masks"]["minPredictedMaskIoU"] >= .7
                if planning:
                    assert stack.vision.rules[spec["rule_id"]].pipeline_digest == pin
                    assert meta["models"] == measurements["activatedModels"]
                    measurements.update(triggerModels=meta["models"], rulePipelineDigest=pin)
                assert meta["frameAgeMs"] < 3000 and not health["expiredEvaluations"] and not health["expiredReferences"]
                measurements.update(liftToReceiptMs=round((time.monotonic() - start) * 1000, 1),
                                    frameAgeMs=meta["frameAgeMs"], masks=meta["masks"], profile=meta["pickupProfile"],
                                    streamDrops=health["streamDrops"], expiredEvaluations=health["expiredEvaluations"],
                                    framesReceived=health["framesReceived"], framesCoalesced=health["framesCoalesced"],
                                    motionSelections=health["motionSelections"], quietRefreshes=health["quietRefreshes"],
                                    profileTrials=health["profileTrials"])
            initial.kill()
            assert await asyncio.wait_for(initial.wait(), 5) == -9

        # Media references can expire sooner than the event. Generate new events with no agent process.
        stack.vision._snapshots.clear()
        stack.vision.device.emit("vision.observation_gap", data={"reason": "simulated", "observationGaps": 1, "streamDrops": 0})
        await stack.vision.trigger_rule_manually(spec["rule_id"])
        types = ["vision.trigger_fired", "vision.observation_gap", "vision.rule_changed"]
        expected = 3
        if interrupt_rule:
            # Only the simulator operator may toggle the rule. The recovering agent can see the interval.
            for enabled in (False, True):
                await stack.vision_action("set_rule_enabled", rule_id=spec["rule_id"], enabled=enabled)
            expected += 2
        async with asyncio.timeout(5):
            while True:
                history = await stack._agent_client.events_read(device_id="vision/gpu_watcher", types=types)
                if len(history.events) >= expected:
                    break
                await asyncio.sleep(.02)
        assert len(history.events) == expected
        previous, token = token, secrets.token_urlsafe(32)
        stack.gateway.set_policy(Policy(stack._gateway_principals()))
        async with child(root, stack.ws_url, token, resume=True, interrupt_rule=interrupt_rule) as resumed:
            result = json.loads(await asyncio.wait_for(resumed.stdout.readline(), 15))
            assert await asyncio.wait_for(resumed.wait(), 5) == 0
        recovered = result["reports"][0]
        # A grant to add a rule must not allow an agent to overwrite a disabled rule.
        async with await Client.connect(stack.ws_url, token=token, strict=True) as scoped:
            for action, args, reason in (
                ("set_rule_enabled", {"rule_id": spec["rule_id"], "enabled": True}, "UNAUTHORIZED"),
                ("add_rule", spec, "OUT_OF_RANGE"),
                ("add_rule", {**spec, "create_only": False}, "OUT_OF_RANGE"),
            ):
                try:
                    await scoped.actions_dry_run("vision/gpu_watcher", action, args)
                except BhmsError as exc:
                    assert exc.bhms_code == reason and not exc.may_have_acted, exc
                else:
                    raise AssertionError(f"unexpected permission to change an existing rule via {action}")
        if interrupt_rule:
            measurements["ruleChanges"] = [r["change"] for r in result["reports"][3:]]
            measurements["ruleCoverage"] = [r["coverage"] for r in result["reports"][3:]]
        assert all(recovered[k] == original[k] for k in ("key", "alertId", "operationId", "time", "status", "channel"))
        assert len(stack.notifier.history) == len(list((root / "alerts").glob("wa-*.json"))) == 1
        assert len(stack.vision.rules) == 1 and stack.llm_calls_total == 0
        for path in (root / "agent").iterdir():
            assert all(value.encode() not in path.read_bytes() for value in (previous, token))
        evidence = {**measurements, "backend": stack.vision.detector.device_used if learned else "fast_cv",
                "openDoorAlerts": 0, "closedDoorAlerts": 1, "initialImageVerified": True,
                "credentialRotated": previous != token, "agentKilledBeforeCommit": True,
                "recoveredOperation": True, "recoveredAlert": True, "recoveredEvidence": recovered["evidence"],
                "coverageWarnings": 1, "manualTests": 1, "manualAlerts": 0, "newAlerts": result["newAlerts"],
                "newRules": result["newRules"], "operationLookups": result["lookups"], "pendingOnSecondDrain": 0,
                "outboxRecords": len(stack.notifier.history), "externalModelCalls": stack.llm_calls_total}
    finally:
        await stack.close()

    if restart_room:
        import gc

        from pickup_monitor import PickupMonitor

        del stack
        gc.collect()
        scene = SimSceneState(sofa_present=True, door_closed=True, adult_present=False, bag_pos=(115, 225))
        stack = Room(root, mode="sim", vision_backend="auto", sim_scene=scene, default_fps=6,
                     auto_handle_triggers_with_claude=False, allow_model_downloads=False)
        stack.vision.store.hub_cache = root / "empty-hub"
        await stack.start()
        try:
            mark = trace_restart(stack, spec["rule_id"], trace) if trace is not None else lambda *a, **kw: None
            ready = stack.vision.readiness()
            expected_gaps = 1
            assert ready["observationGaps"] == expected_gaps and ready["lastGapReason"] == "watcher_restarted"
            mark("restart", reason=ready["lastGapReason"])
            assert not ready["references"] and not ready["pickupConfigured"]
            assert ready["activeModels"] == meta["models"]
            assert ready["pendingRules"] == {spec["rule_id"]: "door labels"}
            reports = []

            async def report_event(info, jpeg):
                mark("agent", event=info["type"], reason=info.get("reason"),
                     manualTest=info.get("manualTest", False), redelivered=info["redelivered"])
                if "alertId" in info:
                    assert jpeg and info["evidence"] == "verified_bytes"
                reports.append(info)

            async with await Client.connect(stack.ws_url, token=token, strict=True) as scoped:
                monitor = PickupMonitor(scoped, root / "agent")
                assert ready["pipelineDigest"] == monitor.config["pipelineDigest"]
                try:
                    await monitor.run(report_event, follow=False)
                except RuntimeError as exc:
                    assert "calibration" in str(exc)
                else:
                    raise AssertionError("monitor accepted lost calibration")
                assert not reports

                async def calibrate():
                    for label in ("closed", "open"):
                        scene.door_closed = label == "closed"
                        await quiet(1)
                        recorded = await stack.vision_action("record_door_reference", state=label)
                        assert recorded["ready"] == (label == "open")
                        mark("label", state=label)
                    scene.door_closed = True
                    await quiet(1)
                    assert stack.vision.rules[spec["rule_id"]].pickup.before is not None

                await calibrate()
                await monitor.run(report_event, follow=False)
                assert [info["reason"] for info in reports] == ["watcher_restarted"], reports
                assert reports[0]["coverage"] == "interrupted"
                if interrupt_coverage:
                    # Start the operator action only after the actual WebSocket subscription is acknowledged.
                    subscribe = scoped.subscribe

                    async def interrupt(**options):
                        subscription = await subscribe(**options)
                        mark("clear")
                        await stack.vision_action("record_door_reference", state="clear")
                        return subscription

                    scoped.subscribe = interrupt
                    try:
                        async with asyncio.timeout(10):
                            await monitor.run(report_event, limit=1)
                    except RuntimeError as exc:
                        assert "calibration" in str(exc)
                    else:
                        raise AssertionError("live subscriber did not stop for missing calibration")
                    finally:
                        scoped.subscribe = subscribe
                    assert reports[-1]["reason"] == "door_calibration_cleared" and not reports[-1]["redelivered"]
                    expected_gaps += 1
                    mark("unmonitored_lift")
                    scene.bag_pos, scene.adult_present = (115, 115), True
                    await quiet(1)
                    assert not stack.vision.rules[spec["rule_id"]].pickup.before
                    scene.bag_pos, scene.adult_present = (115, 225), False
                    await calibrate()
                    assert await monitor.run(report_event, follow=False) == 1
                    assert reports[-1]["redelivered"] and reports[-1]["key"] == reports[-2]["key"]
                    mark("manual")
                    await stack.vision.trigger_rule_manually(spec["rule_id"])
                    async with asyncio.timeout(10):
                        await monitor.run(report_event, limit=1)
                    assert reports[-1]["manualTest"] and len(stack.notifier.history) == 1
                    stack.vision.captures_dir = root / "missing-volume"
                    mark("capture_unavailable")
                mark("lift")
                started = time.monotonic()
                scene.bag_pos, scene.adult_present = (115, 115), True
                try:
                    async with asyncio.timeout(20):
                        while not any("alertId" in info for info in reports):
                            await monitor.run(report_event, limit=1)
                except TimeoutError:
                    mark("timeout")
                    history = await scoped.events_read(device_id="vision/gpu_watcher", types=types)
                    local = stack.vision.server.events
                    retained, _, _ = local.read(after=None, limit=100, types=types)
                    state = stack.vision.readiness()
                    print(json.dumps({"localEvents": [e["type"] for e in retained],
                                      "gatewayEvents": [e.type for e in history.events],
                                      "reports": [info["type"] for info in reports],
                                      "frames": stack.vision.frames_processed, "triggers": stack.vision.triggers_fired,
                                      "detections": [d.wire() for d in stack.vision.latest_detections],
                                      "doorState": state["lastDoorState"], "streamDrops": state["streamDrops"],
                                      "expiredEvaluations": state["expiredEvaluations"],
                                      "gaps": state["observationGaps"]}), file=sys.stderr)
                    raise
                lift_ms = round((time.monotonic() - started) * 1000, 1)
                assert await monitor.run(report_event, follow=False) == 0
                [fresh] = [info for info in reports if "alertId" in info]
                assert not fresh["replayed"] and not fresh["redelivered"]
                assert all(fresh[k] != original[k] for k in ("alertId", "key", "operationId"))
                assert len(stack.notifier.history) == len(list((root / "alerts").glob("wa-*.json"))) == 2
                assert stack.notifier.history[0]["alertId"] == original["alertId"]
                assert stack.notifier.history[1]["alertId"] == fresh["alertId"]
                trigger = stack.vision.triggers[-1]
                assert trigger["metadata"]["models"] == meta["models"]
                assert bool(trigger["snapshotPath"]) != interrupt_coverage
                assert len(stack.vision.triggers) == 1 + int(interrupt_coverage)
                assert not stack.llm_calls_total
                evidence["roomRestart"] = {
                    "activeModels": ready["activeModels"], "pipelineDigest": ready["pipelineDigest"],
                    "labelsBeforeReview": ready["references"], "refusedBeforeCalibration": True,
                    "operatorLabels": 4 if interrupt_coverage else 2, "freshAlert": True, "distinctKeys": True,
                    "liftToReceiptMs": lift_ms, "evidence": fresh["evidence"],
                    "captureSaved": bool(trigger["snapshotPath"]), "manualTests": sum("manualTest" in r for r in reports),
                    "totalOutboxRecords": len(stack.notifier.history), "alertsDuringRestart": 0,
                    "gaps": [r["reason"] for r in reports if "coverage" in r and not r["redelivered"]],
                    "coverageReplays": sum("coverage" in r and r["redelivered"] for r in reports),
                    "downloadsAllowed": stack.vision.store.can_download,
                }
        finally:
            await stack.close()
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--start", type=Path)
    mode.add_argument("--prepare", type=Path)
    parser.add_argument("--models", type=Path, help="model directory for real inference, offline by default")
    parser.add_argument("--plan", action="store_true", help="select a pinned pipeline on the agent host")
    parser.add_argument("--research", action="store_true", help="also query public Hub metadata")
    parser.add_argument("--max-download-bytes", type=int, default=0, help="permit up to this many model file bytes")
    parser.add_argument("--survey", action="store_true", help="locate the camera view from a displaced start before labeling")
    parser.add_argument("--brief", action="store_true", help="limit the first closed-door lift to two frames during refresh")
    parser.add_argument("--interrupt-rule", action="store_true", help="disable and re-enable the rule while disconnected")
    parser.add_argument("--restart-room", action="store_true", help="restart all services offline and test another lift")
    parser.add_argument("--interrupt-coverage", action="store_true",
                        help="clear labels while listening, recalibrate, test manually and lose the capture directory")
    parser.add_argument("--trace", type=Path, help="record post-restart frame and event timings even on failure")
    mode.add_argument("--resume", type=Path)
    mode.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.start or args.resume or args.prepare:
        asyncio.run(agent(args.start or args.resume or args.prepare, args.resume is not None,
                          args.prepare is not None, args.interrupt_rule))
    else:
        for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "TWILIO_AUTH_TOKEN", "WHATSAPP_ACCESS_TOKEN", "ALERT_WEBHOOK_URL"):
            os.environ.pop(name, None)
        if args.brief and not args.models:
            parser.error("--brief requires --models")
        if args.restart_room and not args.models:
            parser.error("--restart-room requires --models")
        if args.interrupt_coverage and not args.restart_room:
            parser.error("--interrupt-coverage requires --restart-room")
        if args.trace and (not args.restart_room or args.trace == args.report):
            parser.error("--trace needs --restart-room and a separate output path")
        planning = None
        if args.survey and args.restart_room:
            parser.error("a new camera boot needs a new survey and view-bound rule")
        if args.plan or args.research or args.max_download_bytes or args.survey:
            if not args.models or args.max_download_bytes < 0:
                parser.error("select --models and a nonnegative download budget")
            planning = {"budget": args.max_download_bytes, "research": args.research, "survey": args.survey}
        with tempfile.TemporaryDirectory() as tmp:
            if args.models:
                (Path(tmp) / "models").symlink_to(args.models.resolve(strict=True), target_is_directory=True)
            trace = [] if args.trace else None
            try:
                report = json.dumps(asyncio.run(experiment(Path(tmp), bool(args.models), args.interrupt_rule,
                                                           planning, args.restart_room, trace, args.interrupt_coverage,
                                                           args.brief)), indent=2)
            finally:
                if args.trace:
                    args.trace.write_text(json.dumps(trace, indent=2) + "\n")
            print(report)
            if args.report:
                args.report.write_text(report + "\n")
