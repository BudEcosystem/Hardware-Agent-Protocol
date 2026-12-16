"""Bind the independent BHMS label observer to a parked installed console session."""

import asyncio
from datetime import datetime
import json
from pathlib import Path
import re
import secrets
import time
import numpy as np
from PIL import Image
from bhms.client import Client
from triAct.camera.owner import advanced
from triAct.console.focus_home import compact, idle, valid_inventory
from triAct.console.installed import reading
from triAct.console.micrometer import JobCancelled
from .codes import decode, require, payload
from .collector import read_native, read_profile, validate_live, compare_corners, profile_digest
from .endpoint import DEVICE


def config(conf, base):
    cfg = conf["slide_identity"]
    require(
        isinstance(cfg, dict)
        and set(cfg) == {"endpoint", "profile"}
        and all(isinstance(s, str) and s.strip() for s in cfg.values()),
        "Supply the label observer endpoint and its qualified profile",
    )
    c = read_profile(base / cfg["profile"])
    require(
        c["fixture"] == conf.get("test_fixture", False)
        and c["ports_file"] == conf["ports"]
        and "loader" in conf
        and all(conf["loader"][k] == c[k] for k in ("registration_id", "cassette_id"))
        and c["camera_id"] != conf["camera_id"]
        and c["camera_serial"] != conf["camera_serial"]
        and len({cfg["endpoint"], c["camera_endpoint"], conf["camera_endpoint"]}) == 3
        and c["camera_output"] != conf["camera_output"],
        "Label reader must bind the same registered loader and a separate camera, store and endpoint",
    )
    require(
        all(
            a in conf["axes"] and all(conf["axes"][a][k] == v[k] for k in ("uid", "boot"))
            for a, v in c["axes"].items()
        ),
        "Label station park axes differ from the installed instrument",
    )
    if ref := conf.get("focus_reference"):
        require(c["scope_id"] == ref["scope_id"], "Label station belongs to another stand")
    return {"endpoint": cfg["endpoint"], "station": c, "digest": profile_digest(c)}


async def connect(stack, cfg):
    client = await stack.enter_async_context(await Client.connect(cfg["endpoint"], strict=True))
    info = (await client.devices_describe(DEVICE)).description
    c = cfg["station"]
    epoch = await reading(client, DEVICE, "service_epoch")
    require(
        info.identity
        and info.identity.model == c["station_id"]
        and info.identity.serial_number == c["camera_serial"]
        and re.fullmatch("[0-9a-f]{32}", epoch)
        and await reading(client, DEVICE, "qualification_digest") == cfg["digest"],
        "Label station device or qualification differs from its installed profile",
    )
    return client, epoch


def preserve(c, receipt, directory, started_utc, accepted_utc):
    frames = receipt["raw_frames"]
    uid = receipt["slide_uid"]
    payload(uid)
    require(
        len(frames) == 2
        and frames[0]["frame_id"] != frames[1]["frame_id"]
        and frames[0]["operation_id"] != frames[1]["operation_id"],
        "Two distinct label exposures are required",
    )
    results = []
    first = None
    for f in frames:
        meta, pixels = read_native(c, f["frame_id"], f["operation_id"], f["sha256"])
        request = datetime.fromisoformat(meta["request_utc"])
        pulled = datetime.fromisoformat(meta["pull_utc"])
        require(
            request.tzinfo
            and pulled.tzinfo
            and started_utc - 0.01
            <= request.timestamp()
            <= pulled.timestamp()
            <= accepted_utc + 0.01,
            "Camera exposure predates the present observer challenge",
        )
        require(
            f["slide_uid"] == uid
            and all(meta[k] == v for k, v in f["settings"].items())
            and list(f["stamp"]) == [meta["sequence"], meta["device_timestamp_us"]]
            and list(f["barrier"])
            == [meta["barrier_sequence"], meta["barrier_device_timestamp_us"]]
            and list(f["stamp"]) != [None, None]
            and advanced(f["barrier"], f["stamp"]),
            "Archived optical clocks or settings disagree",
        )
        ev = decode(pixels, meta["valid_bits"], [0, 0, 1, 1], registration=c["corners_px"])
        require(
            ev["slide_uid"] == uid
            and compare_corners(ev["corners_px"], f["corners_px"]) <= 1
            and compare_corners(ev["corners_px"], c["corners_px"]) <= c["position_tolerance_px"],
            "Sensor pixels disagree with the station UID or surveyed pose",
        )
        if first is not None:
            require(
                first["settings"] == f["settings"]
                and advanced(first["stamp"], f["barrier"])
                and compare_corners(first["corners_px"], f["corners_px"]) <= 2.5,
                "Optical frame pair is stale or unstable",
            )
        first = f
        stem = "label-" + f["frame_id"]
        frame = f"frames/{stem}.png"
        raw = f"raw/{stem}.npy"
        (directory / "frames").mkdir(exist_ok=True)
        (directory / "raw").mkdir(exist_ok=True)
        np.save(directory / raw, pixels, allow_pickle=False)
        (directory / "raw" / (stem + ".json")).write_text(json.dumps(meta, sort_keys=True) + "\n")
        preview = (
            pixels
            if meta["valid_bits"] == 8
            else np.rint(pixels.astype(np.float32) * (255 / (2 ** meta["valid_bits"] - 1))).astype(
                np.uint8
            )
        )
        Image.fromarray(preview).save(directory / frame)
        results.append(
            dict(
                frame=frame,
                raw_frame=raw,
                frame_id=f["frame_id"],
                pixel_sha256=f["sha256"],
                operation_id=f["operation_id"],
                min_pixels_per_module=ev["min_pixels_per_module"],
                native_modulation=ev["native_modulation"],
            )
        )
    return results


async def observe(device, directory):
    cfg = device.conf["slide_identity"]
    c = cfg["station"]
    client, epoch = device.identity
    nonce = secrets.token_hex(16)
    start = time.monotonic_ns()
    started_utc = time.time()
    if device.cancel():
        raise JobCancelled("Stopped before the label camera request")
    async with asyncio.timeout(26):
        op = (
            await client.actions_invoke(
                DEVICE, "observe", dict(challenge=nonce), operation_key=nonce, wait_ms=0
            )
        ).operation
        while not op.settled:
            if device.cancel():
                raise JobCancelled("Stopped during the read-only label observation")
            op = (await client.operations_wait(op.operation_id, 100)).operation
    require(op.state == "completed", f"Parked slide identity refused: {op.error}")
    res = op.result
    r = json.loads(res["receipt_json"])
    require(
        res["service_epoch"] == epoch
        and await reading(client, DEVICE, "service_epoch") == epoch
        and all(
            r[k] == res[k]
            for k in (
                "slide_uid",
                "source_slot",
                "challenge",
                "station_id",
                "camera_serial",
                "host_boot_id",
                "valid_until_monotonic_ns",
            )
        )
        and all(
            r[k] == c[k]
            for k in (
                "scope_id",
                "mount_id",
                "station_id",
                "qualification_id",
                "camera_id",
                "camera_serial",
                "registration_id",
                "cassette_id",
                "controller_boot",
            )
        )
        and r["evidence"]
        == ("fixture-pixels" if device.conf.get("test_fixture") else "camera-pixels"),
        "Label station identity, service epoch, source or registration changed",
    )
    require(set(r["axes"]) == set(c["axes"]), "Incomplete optical station pose")
    for a, expected in c["axes"].items():
        axis = await device.axis_state(a)
        idle(axis)
        require(
            compact(axis) == r["axes"][a] and axis["absolute_pulses"] == expected["pulses"],
            "Stand pose changed after the label observation",
        )
    custody = await device.inventory()
    valid_inventory(custody)
    slot = r["source_slot"]
    require(
        type(slot) is int
        and 1 <= slot <= 6
        and custody["stage"] == r["slot_alias"] == custody["registered_slots"][slot - 1]
        and not custody["slots"][slot - 1]
        and custody["revision"] == r["loader_revision"]
        and all(
            custody[k] == r[k]
            for k in ("cassette_id", "registration_id", "custody_epoch", "controller_boot")
        ),
        "Live loader does not corroborate this physical UID's source shelf and custody",
    )
    validate_live(r, nonce, start)
    accepted = time.monotonic_ns()
    frames = await asyncio.to_thread(preserve, c, r, Path(directory), started_utc, time.time())
    if device.cancel():
        raise JobCancelled("Stopped before publishing the read-only label result")
    return dict(
        **r,
        service_epoch=epoch,
        qualification_digest=cfg["digest"],
        accepted_monotonic_ns=accepted,
        source_images=frames,
        observer_operation_id=op.operation_id,
    )
