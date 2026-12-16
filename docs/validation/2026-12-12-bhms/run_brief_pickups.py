"""Give the simulated camera a fixed number of frames per lift, independent of detector speed."""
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
os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")

RULE = "Alert me when the bag is on the sofa and the door is closed, and someone picks it up."
ACTION = "Check the before and after frames and alert me."
EVENT = "vision.trigger_fired"
# Negative controls include a pulse between two model evaluations and a held object after the door closes.
CASES = [("one-frame", 1), ("pickup", 2), ("pickup", 3), ("pickup", 5), ("pickup", 8),
         ("no-person", 4), ("open", 5), ("door-pulse", 20), ("pickup", 20)]


async def until(condition, timeout=15):
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(.005)


async def experiment(work, args):
    from guardian_agent import QuboGuardianStack
    from qubo_stream_decoder import SimSceneState
    from vision_client import VisionClient

    scene = SimSceneState(sofa_present=True, door_closed=True, adult_present=True, bag_pos=(115, 225))
    room = QuboGuardianStack(work, mode="sim", sim_scene=scene, default_fps=args.fps, vision_backend="auto",
                             auto_handle_triggers_with_claude=True)
    watcher = room.vision
    assert room.notifier.configured_channel == "local_whatsapp_outbox"
    saved_at = {}
    on_alert = room.notifier._on_alert

    def on_saved(record):
        # The notifier invokes this after syncing the file and outbox directory.
        saved_at[record["alertId"]] = time.monotonic()
        on_alert(record)

    room.notifier._on_alert = on_saved
    evaluations = []
    evaluate = watcher.evaluate_frame

    async def trace(jpeg, metadata, **options):
        # Measurement only. The detector receives exactly the ordinary wire data.
        health = watcher.readiness()
        evaluation = {"index": metadata["frameIndex"], "startMs": round(1000 * time.monotonic(), 1),
                      "queueMs": round(1000 * (time.time() - metadata["decodedAt"]), 1)}
        evaluations.append(evaluation)
        result = await evaluate(jpeg, metadata, **options)
        evaluation.update(durationMs=round(1000 * time.monotonic() - evaluation["startMs"], 1),
                          door=watcher.readiness()["lastDoorState"], triggered=bool(result),
                          quiet=watcher.readiness().get("quietRefreshes", 0) > health.get("quietRefreshes", 0))
        if watcher.readiness().get("yieldedRefreshes", 0) > health.get("yieldedRefreshes", 0):
            evaluation["yielded"] = True
        return result

    watcher.evaluate_frame = trace
    report = dict(fps=args.fps, offset=args.offset, instruction=RULE, cases=[])
    stage = "prepare pickup"
    await room.start()
    try:
        client = room._agent_client
        producer = room.camera._decoder
        assert producer is not None
        vision = await VisionClient.discover(client)
        try:
            await room.compile_natural_language_rule(RULE, ACTION, use_llm=False)
        except ValueError as exc:
            assert "Label" in str(exc)
        else:
            raise AssertionError("accepted an uncalibrated door")
        for state in ("closed", "open"):
            stage = f"calibrate {state}"
            scene.door_closed = state == "closed"
            target = watcher.frames_processed + 4
            await until(lambda: watcher.frames_processed >= target)
            label = await vision.action("record_door_reference", state=state)
            assert label["ready"] == (state == "open")
        ready = await vision.readiness()
        report.update(models=ready["activeModels"], profile=ready["pickupProfile"], backend=ready["device"],
                      pipelineDigest=ready["pipelineDigest"])
        if ready["device"] == "cuda":
            import torch
            report["cudnnBenchmark"] = torch.backends.cudnn.benchmark
        # Record wall time for model stages even if the watcher discards a late result.
        # Only the single evaluator is active when these rules invoke inference.
        detect = watcher.detector.detect_sync
        compare = watcher.appearance.compare

        if args.refresh_policy != "auto":
            watcher._refresh_after_s = 2.5
        report.update(refreshPolicy=args.refresh_policy, refreshAfterMs=round(watcher._refresh_after_s * 1000))

        def timed(function, field):
            def measure(*inputs, **options):
                entry = evaluations[-1]
                if args.refresh_policy == "original":
                    # Reproduce the previous scheduler in this process only.
                    options.pop("interrupt", None)
                begin = time.monotonic()
                try:
                    return function(*inputs, **options)
                finally:
                    entry[field] = round(1000 * (time.monotonic() - begin), 1)
            return measure

        watcher.detector.detect_sync = timed(detect, "detectorMs")
        watcher.appearance.compare = timed(compare, "maskPairMs")
        if ready.get("profileTrials"):
            report["profileTrials"] = ready["profileTrials"]
        print("prepared", report["backend"], report["profile"], flush=True)
        for case, frames in CASES:
            stage = f"{case} {frames} setup"
            scene.door_closed, scene.bag_pos, scene.adult_present = True, (115, 225), False
            start = await vision.readiness()
            before = (await client.events_read(types=[EVENT])).cursor
            notifications = len(room.notifier.history)
            triggers = len(room.received_triggers)
            result = await room.compile_natural_language_rule(RULE, ACTION, use_llm=False)
            rid = result["rule"]["ruleId"]
            rule = watcher.rules[rid]
            assert rule.min_consecutive_frames == 2
            await until(lambda: rule.pickup.before is not None)
            stage = f"{case} {frames} observations"
            # Start in a known phase of the detector's cycle. Control the duration only by camera frame count.
            edge = len(evaluations)
            if args.during_refresh:
                # Synchronize only the stimulus. Analysis never consumes ground truth from the simulator.
                await until(lambda: len(evaluations) > edge and watcher._infer_lock.locked())
                edge = len(evaluations) - 1
                report["duringRefresh"] = True
            else:
                await until(lambda: len(evaluations) > edge)
            offset = producer.frames_decoded + args.offset
            await until(lambda: producer.frames_decoded >= offset)
            first = producer.frames_decoded + 1
            started = time.monotonic()
            scene.adult_present = case != "no-person"
            scene.door_closed = case not in ("open", "door-pulse")
            scene.bag_pos = (115, 115)
            if case == "door-pulse":
                await until(lambda: producer.frames_decoded >= first + 1)
                assert producer.frames_decoded == first + 1
                scene.door_closed = True
            last = first + frames - 1
            await until(lambda: producer.frames_decoded >= last)
            assert producer.frames_decoded == last
            scene.door_closed, scene.bag_pos, scene.adult_present = True, (115, 225), False
            await until(lambda: any(e["index"] > last and "triggered" in e for e in evaluations[edge:]))
            after = await vision.readiness()
            page = await client.events_read(after=before, types=[EVENT])
            assert not page.gap and all(e.data["ruleId"] == rid for e in page.events)
            if page.events:
                await until(lambda: len(room.notifier.history) > notifications, 3)
            hits = list(room.received_triggers)[triggers:]
            assert all(t["ruleId"] == rid for t in hits)
            assert len(hits) == len(page.events) == len(room.notifier.history) - notifications
            assert [h["triggerId"] for h in hits] == [e.data["triggerId"] for e in page.events]
            trace_rows = [{**e, "index": e["index"] - first, "startMs": round(e["startMs"] - started * 1000, 1)}
                          for e in evaluations[edge:] if "triggered" in e]
            counts = {k: after[k] - start[k] for k in ("streamDrops", "observationGaps", "expiredEvaluations",
                       "framesReceived", "framesCoalesced", "motionSelections", "doorInterruptions", "quietRefreshes",
                       "yieldedRefreshes") if k in after}
            row = dict(case=case, frames=frames, first=first, last=last, expected=case == "pickup", events=len(page.events),
                       notifications=len(hits), trace=trace_rows, **counts)
            if hits:
                hit, = hits
                event, = page.events
                receipt, = room.notifier.history[notifications:]
                assert receipt["status"] == "delivered_to_outbox" and receipt["channel"] == "local_whatsapp_outbox"
                assert receipt["ruleId"] == rid and hit["summary"] in receipt["message"]
                saved = room.notifier.outbox_dir / f"{receipt['alertId']}.json"
                assert json.loads(saved.read_bytes()) == receipt
                assert event.data["manualTest"] is False and event.data["pipelineDigest"] == ready["pipelineDigest"]
                assert event.data["snapshotPath"] == "" and event.data["snapshotDigest"] == hit["snapshotDigest"]
                assert receipt["snapshotPath"] == hit["snapshotPath"]
                capture = Path(receipt["snapshotPath"]).resolve(strict=True)
                assert capture.parent == watcher.captures_dir.resolve()
                assert await vision.snapshot(event) == capture.read_bytes()
                row.update(liftToOutboxMs=round(1000 * (saved_at[receipt["alertId"]] - started), 1),
                           outboxStatus=receipt["status"], verifiedSnapshot=event.data["snapshotDigest"])
                meta = hit["metadata"]
                row.update(frameAgeMs=meta["frameAgeMs"], maskScore=meta["masks"]["minPredictedMaskIoU"],
                           doorEvidence=meta["doorEvidence"], matchingModels=meta["models"] == ready["activeModels"])
            report["cases"].append(row)
            print(case, frames, row["events"], [x["index"] for x in trace_rows], counts, flush=True)
            await vision.action("remove_rule", rule_id=rid)
            report.update(externalModelCalls=room.llm_calls_total, localNotifications=len(room.notifier.history))
            args.report.write_text(json.dumps(report, indent=2) + "\n")
    except Exception as exc:
        state = watcher.readiness()
        report.update(outcome="incomplete", checkpoint=stage, errorType=type(exc).__name__,
                      externalModelCalls=room.llm_calls_total, localNotifications=len(room.notifier.history),
                      diagnostics={k: state[k] for k in ("profileTrials", "expiredEvaluations", "streamDrops",
                                                         "observationGaps", "lastDoorState", "cameraFresh")})
        args.report.write_text(json.dumps(report, indent=2) + "\n")
        raise
    finally:
        await room.close()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--fps", type=int, default=6)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--during-refresh", action="store_true", help="Wait for a model call on the resting scene")
    parser.add_argument("--refresh-policy", choices=["auto", "original", "checkpoints"], default="auto",
                        help="Compare against fixed 2.5 s resting checks without or with CPU checkpoints")
    args = parser.parse_args()
    if args.offset < 0 or args.fps <= 0:
        parser.error("fps must be positive and offset must be nonnegative")
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "models").symlink_to(args.models.resolve(strict=True), target_is_directory=True)
        asyncio.run(experiment(Path(tmp), args))
