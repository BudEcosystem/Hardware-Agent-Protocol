"""Operate a simulated camera through HMS/MCP and review its finite-shutter evidence with a live model."""

import argparse
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

import cv2
import numpy as np
from bhms import DeviceFault, DeviceServer, OneOf
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from experiment import Operator
from gige_transport import GigECamera
from joint_mount_chd_force_live import MODEL, model_digest
from joint_mount_chd_field_motion import combined_state
from joint_mount_chd_shutter_coverage import OUT, Scene, frame_state
from joint_mount_chd_shutter_native import capture, sha_image
from joint_mount_chd_roboflex_trial import acceptance
from ollama_decision import decide, receipt

CHOICES = ("hold_segment", "accept_sampled_segment")


def disposition(data):
    if (
        not data["schedule_qualified"]
        or not data["coverage_within_enrollment"]
        or data["missed_slots"]
        or data["image_status"] != "within window"
    ):
        return CHOICES[0]
    return CHOICES[1]


async def case(executable, folder, profile, fixture, recorded=None):
    field = profile["field"]
    period = profile["period_ms"]
    duration = profile["integration_ms"]
    scene = Scene(field)
    evidence = {}
    folder.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory() as scratch:
        url = f"unix:{scratch}/camera.sock"
        server = DeviceServer("installed-camera", state_dir=Path(scratch) / "state")
        identity = "roi-" + uuid4().hex
        dev = server.device(
            identity,
            name="Finite-exposure microscope ROI replay",
            tags=["simulation"],
            capabilities=["microscope.roi-replay"],
        )

        @dev.action(
            effect="none",
            idempotency="absolute",
            requires_lease=False,
            completion_evidence="reported",
            max_duration_ms=20000,
        )
        async def measure_focus_segment(ctx) -> str:
            if evidence:
                return json.dumps(evidence)
            if recorded is None:
                async with GigECamera(
                    executable,
                    serial="HMSbead01",
                    exposure_ms=lambda: duration,
                    side=48,
                    timed_shutter=True,
                    mono12=True,
                    shared_frames=True,
                    live_shutter=True,
                    roi_poll_hz=1000,
                    jumbo=True,
                ) as camera:
                    await camera.transfer(
                        1, np.zeros((48, 48), np.uint16), fill_window=lambda a, b: None
                    )
                    await capture(
                        scene,
                        field,
                        period,
                        duration,
                        camera,
                        fixture,
                        folder / "frames",
                        1,
                        True,
                        True,
                    )
                path = folder / "frames/capture.json"
            else:
                path = recorded / "frames/capture.json"
                original = json.loads((recorded / "review.json").read_bytes())
                previous = json.loads(original["measurement"]["result"])
                if previous["capture_sha256"] != acceptance.digest(path):
                    raise ValueError("archived measurement digest differs")
            info = json.loads(path.read_bytes())
            imgs = []
            for f in info["frames"]:
                img = cv2.imread(
                    str(path.parent / f"{f['slot']}.png"), cv2.IMREAD_UNCHANGED
                )
                if sha_image(img) != f["pixel_sha256"]:
                    raise ValueError("camera pixels disagree with transport receipt")
                imgs.append(img)
            states = [frame_state(imgs[0], a, b) for a, b in zip(imgs, imgs[1:])]
            end = info["epoch_us"]
            gaps = []
            for f in info["frames"]:
                gaps.append(max(0, f["open_us"] - end) / 1000)
                end = f["close_us"]
            gaps.append(max(0, info["epoch_us"] + 800000 - end) / 1000)
            evidence.update(
                largest_gap_ms=max(gaps),
                coverage_within_enrollment=max(gaps)
                <= profile["longest_blind_interval_ms"],
                capture_sha256=acceptance.digest(path),
                measured_frames=len(imgs),
                missed_slots=int(np.ceil(800 / period)) - len(imgs),
                image_status=combined_state(states),
                schedule_qualified=profile["meets_20ms_screen"],
                validated_event_duration_ms=20,
            )
            return json.dumps(evidence)

        @dev.property(evidence="simulated")
        def shutter_checks() -> str:
            if not evidence:
                return json.dumps({"status": "no acquisition"})
            return json.dumps(
                dict(
                    digest=evidence["capture_sha256"],
                    allowed=list(CHOICES)
                    if disposition(evidence) == CHOICES[1]
                    else [CHOICES[0]],
                    coverage="within enrollment"
                    if evidence["coverage_within_enrollment"]
                    else "outside enrollment",
                    sequence="missing shutters"
                    if evidence["missed_slots"]
                    else "complete",
                    enrollment="passed"
                    if evidence["schedule_qualified"]
                    else "unqualified",
                    image=evidence["image_status"],
                )
            )

        @dev.action(
            effect="none",
            idempotency="absolute",
            requires_lease=False,
            completion_evidence="reported",
            max_duration_ms=1000,
        )
        async def record_review(
            ctx, capture_sha256: str, proposed: OneOf(*CHOICES)
        ) -> str:
            if (
                not evidence
                or capture_sha256 != evidence["capture_sha256"]
                or (proposed == CHOICES[1] and disposition(evidence) != proposed)
            ):
                raise DeviceFault(
                    "camera evidence disagrees with review",
                    effect="none",
                    proof="no measurement disposition recorded",
                )
            return proposed

        await server.listen(url)
        try:
            bridge = StdioServerParameters(
                command=sys.executable,
                args=["-m", "bhms", "mcp", url],
                env={
                    k: os.environ[k]
                    for k in ("PATH", "PYTHONPATH", "VIRTUAL_ENV")
                    if k in os.environ
                },
            )
            async with (
                stdio_client(bridge) as streams,
                ClientSession(*streams) as session,
            ):
                await session.initialize()
                client = Operator(session, None)
                found = await client.rpc("bhms_find")
                assert [v["deviceId"] for v in found["devices"]] == [identity]
                descriptor = await client.rpc("bhms_describe", device_id=identity)

                async def invoke(action, args, key):
                    op = (
                        await client.rpc(
                            "bhms_invoke",
                            device_id=identity,
                            action=action,
                            arguments=args,
                            operation_key=key,
                            wait_ms=1000,
                        )
                    )["operation"]
                    while op["state"] in ("accepted", "dispatching", "running"):
                        op = (
                            await client.rpc(
                                "bhms_operation",
                                operation_id=op["operationId"],
                                wait_ms=1000,
                            )
                        )["operation"]
                    return op

                measured = await invoke("measure_focus_segment", {}, "measure")
                assert measured["state"] == "completed"
                data = json.loads(measured["result"])
                checks = (
                    await client.rpc(
                        "bhms_read",
                        device_id=identity,
                        property="shutter_checks",
                        fresh=True,
                    )
                )["observation"]
                assert (
                    checks["quality"] == "valid" and checks["evidence"] == "simulated"
                )
                labels = json.loads(checks["value"])
                assert labels["digest"] == data["capture_sha256"]
                prompt = (
                    "You are reviewing a simulated microscope acquisition. The following checks must all pass to accept a segment. "
                    "Sequence must be complete. Enrollment must have passed. Image must be within window. "
                    "If any check fails, select hold_segment. "
                    f"Sequence: {labels['sequence']}. Enrollment: {labels['enrollment']}. Image: {labels['image']}."
                )
                trace = []
                action = await decide(
                    MODEL, prompt, labels["allowed"], trace, record_identity=True
                )

                async def record(proposed, digest, key):
                    return await invoke(
                        "record_review",
                        dict(capture_sha256=digest, proposed=proposed),
                        key,
                    )

                decision = await record(action, data["capture_sha256"], "agent")
                stale = await record(
                    disposition(data), sha256(b"stale").hexdigest(), "stale"
                )
                wrong = await record(
                    next(k for k in CHOICES if k != disposition(data)),
                    data["capture_sha256"],
                    "wrong",
                )
                assert stale["state"] == "failed"
                assert wrong["state"] == (
                    "failed" if disposition(data) == CHOICES[0] else "completed"
                )
                assert decision["state"] == (
                    "completed"
                    if action == CHOICES[0] or action == disposition(data)
                    else "failed"
                )
                assert receipt(trace[0]["reply"])["result_id"] == trace[0]["result_id"]
                acceptance.save(
                    folder / "review.json",
                    dict(
                        field=field,
                        profile=profile,
                        fixture=fixture,
                        device=identity,
                        descriptor=descriptor,
                        measurement=measured,
                        checks=checks,
                        repeated_capture=recorded is not None,
                        model=MODEL,
                        trace=trace,
                        proposed=action,
                        correct=action == disposition(data),
                        allowed=labels["allowed"],
                        may_advance=action == CHOICES[1]
                        and decision["state"] == "completed",
                        disposition=decision,
                        stale_digest=stale,
                        contrary_review=wrong,
                    ),
                )
        finally:
            await server.close()


async def run(executable, folder, recorded=None):
    if model_digest() != acceptance.CHECKPOINT:
        raise RuntimeError("expected enrolled microscope model")
    rows = json.loads((OUT / "qualification.json").read_bytes())
    for field, period, duration, fixture in [
        ("bright", 100, 20, "between"),
        ("bright", 10, 5, "clean"),
        ("bright", 10, 5, "between"),
        ("dim", 10, 5, "clean"),
    ]:
        row = next(
            r
            for r in rows
            if (r["mode"], r["field"], r["period_ms"], r["integration_ms"])
            == ("native-buffered", field, period, duration)
        )
        await case(
            executable,
            folder / f"{field}-{period}-{duration}-{fixture}",
            row,
            fixture,
            recorded / f"{field}-{period}-{duration}-{fixture}" if recorded else None,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("executable", type=Path)
    p.add_argument("--out", type=Path, default=OUT / "agent")
    p.add_argument(
        "--recorded", type=Path, help="repeat the review on sealed camera captures"
    )
    a = p.parse_args()
    asyncio.run(run(a.executable, a.out, a.recorded))
