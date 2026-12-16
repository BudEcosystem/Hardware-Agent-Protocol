"""Locate a pickup view with a BHMS camera and watcher. Movement is limited to the supplied positions and origin."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
from typing import Any

from bhms.client import Client
from bhms.protocol.stream_support import STREAM_EXTENSION
from vision_client import VisionClient, pickup_prompts

Pose = tuple[int, int]


def _point(x, y) -> Pose:
    if not (type(x) in (int, float) and type(y) in (int, float)
            and -1000 <= x <= 1000 and -500 <= y <= 150 and int(x) == x and int(y) == y):
        raise ValueError("Expected a Qubo position with integer x from -1000 to 1000 and y from -500 to 150")
    return int(x), int(y)


def _words(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"\w+", text.lower())) - {"a", "an", "the"}


def _queries(prompts):
    base = [*prompts, "a door", "a person"]
    other = ["a window", "a mug", "a table", "a desk", "a laptop"]
    return base, base + [name for name in other if name not in base]


def _locate(detections, prompts, width, height):
    """Apply the resting relation in PickupTracker to one view. Door state requires separate calibration."""
    if not isinstance(detections, list):
        raise ValueError("Invalid detection report")
    roles = {_words(p): [] for p in prompts}
    doors = []
    for detection in detections:
        score = detection["score"]
        if type(score) not in (int, float) or not 0 <= score <= 1:
            raise ValueError("Invalid detection score")
        if score < 0.5:
            continue
        words = _words(detection["label"])
        if "door" in words:
            if words not in ({"door"}, {"open", "door"}, {"closed", "door"}):
                return "ambiguous"
            found = doors
        elif words in roles:
            found = roles[words]
        else:
            continue
        box = detection["box"]
        if len(box) != 4 or any(type(n) not in (int, float) or not math.isfinite(n) for n in box):
            raise ValueError("Invalid detection box")
        x, y, right, bottom = box
        # Detector coordinates near the image edge can differ by a fraction of a pixel.
        if not (2 <= x < right <= width - 2 and 2 <= y < bottom <= height - 2):
            return "cropped"
        found.append(box)
    if any(len(boxes) > 1 for boxes in (*roles.values(), doors)):
        return "ambiguous"
    if not all((*roles.values(), doors)):
        return "incomplete"
    x, y, right, bottom = doors[0]
    if min(right - x, bottom - y) < 16:
        return "door_too_small"
    target, support = (roles[_words(p)][0] for p in prompts)
    cx = (target[0] + target[2]) / 2
    if not (support[0] <= cx <= support[2] and support[1] <= target[3] <= support[3]):
        return "off_support"
    return target, support, doors[0]


def _overlap(a, b):
    dx = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    dy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    area = sum((box[2] - box[0]) * (box[3] - box[1]) for box in (a, b))
    return dx * dy / (area - dx * dy)


def _assess(scan: dict, prompts: list[str]) -> str:
    width, height = scan["width"], scan["height"]
    original = json.loads(scan["detectionsJson"])
    comparison = json.loads(scan["comparisonJson"])
    if (type(width) is not int or type(height) is not int or min(width, height) < 16
            or not isinstance(original, list) or len(original) != scan["detectionsCount"]):
        raise ValueError("Invalid detection report")
    first = _locate(original, prompts, width, height)
    second = _locate(comparison, prompts, width, height)
    if isinstance(first, str):
        return first
    if isinstance(second, str) or any(_overlap(a, b) < 0.5 for a, b in zip(first, second, strict=True)):
        return "disagreement"
    return "candidate"


def _view(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{32}", value):
        raise RuntimeError("Missing camera view ID")
    return value


async def _read(client, device, prop):
    result = (await client.properties_read(device, prop, fresh=True)).observation
    if result is None or result.quality != "valid":
        raise RuntimeError(f"Missing current {device}/{prop}")
    return result.value


async def _idle(watcher: VisionClient) -> dict:
    ready = await watcher.readiness()
    if ready["references"] or await _read(watcher.client, watcher.device_id, "active_rules_count") != 0:
        raise RuntimeError("Survey requires a watcher without enabled rules or door labels")
    return ready


async def _position(camera: VisionClient) -> tuple[str, Pose]:
    async def read(prop):
        return await _read(camera.client, camera.device_id, prop)

    view = _view(await read("view_id"))
    if (await read("camera_online") is not True or await read("stream_active") is not True
            or await read("privacy_enabled") is not False or await read("motion_tracking") is not False
            or await read("ptz_moving") is not False):
        raise RuntimeError("Survey requires a stationary streaming camera with tracking and privacy mode off")
    pose = _point(await read("pan_deg"), await read("tilt_deg"))
    if await read("view_id") != view:
        raise RuntimeError("Camera moved during the position read")
    return view, pose


async def _stationary(watcher, source, view, pipeline):
    try:
        async with asyncio.timeout(10):
            while True:
                ready = await watcher.readiness()
                if ((ready["cameraDeviceId"], ready["cameraStream"]) != source
                        or ready["pipelineDigest"] != pipeline or not ready["detectorLoaded"]):
                    raise RuntimeError("Watcher source or detector changed")
                if ready["cameraFresh"] and ready["viewId"] == view:
                    return
                await asyncio.sleep(.15)
    except TimeoutError:
        raise RuntimeError("No fresh stationary frame matched the requested view. Check the camera position.") from None


async def survey_pickup(watcher: VisionClient, instruction: str, positions: list[Pose], *,
                        research: bool = False, max_download_bytes: int = 0) -> dict:
    """Inspect the current frame, then the supplied points in order. Park on a match, restore on a clean miss."""
    prompts = pickup_prompts(instruction)
    if not prompts:
        raise ValueError("Expected a pickup request naming one object, its support and a closed door")
    points = [_point(*point) for point in positions]
    if len(set(points)) != len(points):
        raise ValueError("Provide distinct camera positions")
    if type(max_download_bytes) is not int or max_download_bytes < 0:
        raise ValueError("Invalid download budget")
    client = watcher.client
    ready = await _idle(watcher)
    source = (ready["cameraDeviceId"], ready["cameraStream"])
    camera = VisionClient(client, source[0])
    desc = (await client.devices_describe(camera.device_id)).description
    service = (await client.devices_describe(watcher.device_id)).description
    stream = (desc.extensions or {}).get(STREAM_EXTENSION, {}).get("sources", {}).get(source[1])
    move = desc.actions.get("pan_tilt_move")
    scan = service.actions.get("scan_latest_frame")
    if (desc.device_id != source[0] or service.device_id != watcher.device_id
            or not stream or stream.get("mediaType") != "image/jpeg"
            or not {"bhms.vision.camera", "bhms.motion.ptz"} <= set(desc.capabilities)
            or not move or not move.requires_lease or not move.resources or not scan
            or "comparison_prompts" not in scan.input["properties"]
            or any("expected_view_id" not in action.input["properties"] for action in (move, scan))):
        raise RuntimeError("The camera and watcher do not support matching moves to JPEG scans")
    start_view, origin = await _position(camera)
    plan = None
    pipeline = None
    if ready["backend"] != "fast_cv":
        from vision_research import plan_models

        plan = await plan_models(watcher, instruction=instruction, online=research, max_download_bytes=max_download_bytes)
        ready = await plan.activate(watcher)
        pipeline = plan.digest
    await _stationary(watcher, source, start_view, pipeline)
    limits = client.server.capabilities.leases
    if not limits or limits.max_ttl_ms < move.max_duration_ms:
        raise RuntimeError("Cannot hold the camera lease for one move")
    ttl = min(limits.max_ttl_ms, max(limits.min_ttl_ms, 60000))
    report = {"watcher": watcher.device_id, "camera": source[0], "stream": source[1],
              "pipelineDigest": pipeline, "models": ready["activeModels"], "backend": ready["device"],
              "plan": plan.report if plan else None, "prompts": prompts, "origin": list(origin),
              "views": [], "selected": None}
    view, position = start_view, origin

    async def verify():
        current = (await client.leases_renew(grant.lease_id, ttl)).lease
        if (current.state != "active" or current.lease_id != grant.lease_id or current.fence != grant.fence
                or not set(move.resources) <= set(current.resources) or current.ttl_ms < move.max_duration_ms):
            raise RuntimeError("Camera lease changed during survey")
        if await _position(camera) != (view, position):
            raise RuntimeError("The camera position changed outside the survey")
        await _idle(watcher)

    async def turn(point):
        nonlocal view, position
        await verify()
        result = await camera.action("pan_tilt_move", x=point[0], y=point[1], expected_view_id=view,
                                     lease_id=grant.lease_id, description_digest=desc.digest)
        if (_point(result["panDeg"], result["tiltDeg"]) != point or _view(result["viewId"]) == view):
            raise RuntimeError("Camera did not confirm the requested view. Check its position.")
        view, position = result["viewId"], point
        await _stationary(watcher, source, view, pipeline)

    grant = (await client.leases_acquire(move.resources, ttl, wait_ms=0)).lease
    try:
        for point in [origin, *(p for p in points if p != origin)]:
            if point != position:
                await turn(point)
            await verify()
            base, context = _queries(prompts)
            result = await watcher.action("scan_latest_frame", prompts=base, comparison_prompts=context,
                                          min_confidence=0.5, expected_view_id=view, description_digest=service.digest)
            if ((result["cameraDeviceId"], result["cameraStream"]) != source or result["viewId"] != view
                    or _point(result["panDeg"], result["tiltDeg"]) != point
                    or not re.fullmatch("sha256:[0-9a-f]{64}", result["frameDigest"])
                    or not 0 <= result["frameAgeMs"] < 3000):
                raise RuntimeError("Scan evidence does not match the requested view")
            reason = _assess(result, prompts)
            await _stationary(watcher, source, view, pipeline)
            await verify()
            report["views"].append({"position": list(point), "viewId": view, "frameDigest": result["frameDigest"],
                                    "frameAgeMs": result["frameAgeMs"], "result": reason,
                                    "detections": json.loads(result["detectionsJson"]),
                                    "comparison": json.loads(result["comparisonJson"])})
            if reason == "candidate":
                report["selected"] = list(point)
                break
        if report["selected"] is None and position != origin:
            await turn(origin)
            await verify()
        report.update(finalPosition=list(position), finalViewId=view)
    except BaseException as fault:
        # Preserve the movement outcome even when the connection has been lost.
        try:
            await client.leases_release(grant.lease_id)
        except Exception as release_error:
            fault.add_note(f"Camera lease release also failed ({type(release_error).__name__}). Check lease expiry.")
        raise
    await client.leases_release(grant.lease_id)
    return report


async def main(args) -> int:
    async with await Client.connect(args.endpoint, token=os.environ.get("BHMS_TOKEN"), strict=True) as client:
        watcher = await VisionClient.discover(client, args.watcher)
        result = await survey_pickup(watcher, args.instruction, args.position, research=args.research,
                                     max_download_bytes=args.max_download_bytes)
        print(json.dumps(result, indent=2))
        return 0 if result["selected"] is not None else 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("endpoint")
    parser.add_argument("instruction")
    parser.add_argument("--watcher")
    parser.add_argument("--position", nargs=2, metavar=("X", "Y"), action="append", default=[], type=int,
                        help="allow a PTZ move to these Qubo coordinates after a miss, repeat in search order")
    parser.add_argument("--research", action="store_true", help="inspect public model metadata during planning")
    parser.add_argument("--max-download-bytes", type=int, default=0)
    raise SystemExit(asyncio.run(main(parser.parse_args())))
