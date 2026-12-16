"""Capture microscope motion through a timed Aravis ROI and replay the measured shutter windows."""

import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import time

import cv2
import numpy as np

from gige_transport import GigECamera
from joint_mount_chd_field_motion import combined_state
from joint_mount_chd_shutter_coverage import (
    OUT,
    HORIZON_MS,
    SEED,
    Excursion,
    Scene,
    ShutterTable,
    frame_state,
)
from joint_mount_chd_roboflex_trial import acceptance

# Same nominal event times for every capture. Rendering uses actual camera timing.
TESTS = {
    "clean": None,
    "between": Excursion(240, 20),
    "brief": Excursion(235, 8),
    "long": Excursion(225, 40),
}
TIMINGS = ((100, 20), (25, 5), (25, 20), (20, 10), (12.5, 8), (10, 5))


def sha_image(image):
    return sha256(image.astype("<u2", copy=False).tobytes()).hexdigest()


async def capture(
    scene,
    field,
    period,
    duration,
    camera,
    label,
    folder,
    sequence,
    precompute,
    buffered,
):
    event = TESTS[label]
    folder.mkdir(parents=True, exist_ok=False)
    table = ShutterTable(scene, event) if precompute else None
    sensor_clock = getattr(camera, "sensor_clock", False)
    epoch = (
        await camera.arm_roi_burst()
        if sensor_clock
        else time.monotonic_ns() // 1000 + 30000
    )
    rows = []
    saved = []
    grace_us = round(period * 1000 / 5) if buffered else 0
    slot = 0
    while slot * period < HORIZON_MS:
        due = epoch + round(slot * period * 1000)
        if not sensor_clock:
            await asyncio.sleep(max(0, (due - time.monotonic_ns() // 1000) / 1e6))
        pixels = np.zeros((48, 48), np.uint16)
        seed = SEED + slot

        def integrate(opened, closed):
            start, end = (opened - epoch) / 1000, (closed - epoch) / 1000
            pixels[:] = (
                table.exposure(start, end, seed)
                if table
                else scene.exposure(start, end, event, seed)
            )

        sequence += 1
        received = await camera.transfer(sequence, pixels, fill_window=integrate)
        row = dict(
            camera.frames[sequence], seq=sequence, slot=slot, due_us=due, seed=seed
        )
        if row["pixel_sha256"] != sha_image(received):
            raise ValueError("pixel evidence differs from received ROI")
        if buffered:
            saved.append((slot, received.copy()))
        elif not cv2.imwrite(str(folder / f"{slot}.png"), received):
            raise OSError("unable to save received ROI")
        rows.append(row)
        # Discard expired slots. Never compress the schedule to catch up.
        if sensor_clock:
            if (
                row["sensor_slot"] != slot
                or row["sensor_due_us"] != due
                or not 1 <= row["sensor_pending"] <= 80
            ):
                raise ValueError("out-of-order native sensor window")
            slot += 1
            continue
        slot = max(
            slot + 1,
            (time.monotonic_ns() // 1000 - epoch - grace_us) // round(period * 1000)
            + 1,
        )
    for slot, image in saved:
        if not cv2.imwrite(str(folder / f"{slot}.png"), image):
            raise OSError("unable to save buffered ROI")
    acceptance.save(
        folder / "capture.json",
        dict(
            field=field,
            period_ms=period,
            integration_ms=duration,
            fixture=label,
            precomputed=precompute,
            epoch_us=epoch,
            frames=rows,
            route_sha256=scene.route_sha256,
            volume_sha256=scene.volume_sha256,
        ),
    )
    return sequence


async def run(executable, out, poll_hz, precompute, buffered):
    out.mkdir(parents=True, exist_ok=False)
    acceptance.save(
        out / "source.json",
        dict(
            poll_hz=poll_hz,
            buffered=buffered,
            precomputed=precompute,
            executable_sha256=acceptance.digest(executable),
            capture_source=acceptance.digest(Path(__file__)),
            fixture_source=acceptance.digest(
                Path(__file__).parent / "workcell/gige/loopback.c"
            ),
        ),
    )
    for period, duration in TIMINGS + ((12.5, 6), (12.5, 7)) if buffered else TIMINGS:
        async with GigECamera(
            executable,
            serial="HMSbead01",
            exposure_ms=lambda: duration,
            side=48,
            timed_shutter=True,
            mono12=True,
            shared_frames=True,
            live_shutter=True,
            roi_poll_hz=poll_hz,
            jumbo=buffered,
        ) as camera:
            await camera.transfer(
                1, np.zeros((48, 48), np.uint16), fill_window=lambda start, end: None
            )
            seq = 1
            for field in ("bright", "dim"):
                scene = Scene(field)
                for label in TESTS:
                    dest = out / f"{period:g}-{duration}" / field / label
                    seq = await capture(
                        scene,
                        field,
                        period,
                        duration,
                        camera,
                        label,
                        dest,
                        seq,
                        precompute,
                        buffered,
                    )
                    scene.rates.clear()


def verify(folder):
    """Replay pixels from actual measured windows. Report coverage separately from optical decisions."""
    summaries = []
    for path in sorted(folder.glob("*/*/*/capture.json")):
        row = json.loads(path.read_bytes())
        period = row["period_ms"]
        duration = row["integration_ms"]
        scene = Scene(row["field"])
        event = TESTS[row["fixture"]]
        assert (
            row["route_sha256"] == scene.route_sha256
            and row["volume_sha256"] == scene.volume_sha256
        )
        table = ShutterTable(scene, event) if row.get("precomputed") else None
        frames = row["frames"]
        windows = []
        states = []
        prev = None
        for f in frames:
            start = (f["open_us"] - row["epoch_us"]) / 1000
            end = (f["close_us"] - row["epoch_us"]) / 1000
            assert f["device_serial"] == "HMSbead01" and f["pfnc"] == 0x01100005
            assert f["exposure_readback_us"] == duration * 1000
            assert (
                f["due_us"]
                <= f["trigger_us"]
                <= f["open_us"]
                <= f["close_us"] - duration * 1000
            )
            assert f["close_us"] <= f["render_end_us"] <= f["receive_us"]
            assert f["due_us"] == row["epoch_us"] + round(f["slot"] * period * 1000)
            if prev:
                assert f["slot"] > prev["slot"] and f["seq"] == prev["seq"] + 1
                assert f["gvsp_frame_id"] == prev["gvsp_frame_id"] % 65535 + 1
                assert (
                    f["device_timestamp_ns"] > prev["device_timestamp_ns"]
                    and f["open_us"] >= prev["close_us"]
                )
            got = cv2.imread(
                str(path.parent / f"{f['slot']}.png"), cv2.IMREAD_UNCHANGED
            )
            expected = (
                table.exposure(start, end, f["seed"])
                if table
                else scene.exposure(start, end, event, f["seed"])
            )
            assert (
                got.shape == (48, 48)
                and got.dtype == np.uint16
                and sha_image(got) == f["pixel_sha256"] == sha_image(expected)
            )
            if prev is None:
                anchor = got
            else:
                states.append(frame_state(anchor, previous_image, got))
            previous_image = got
            prev = f
            windows.append((start, end))
        # Gaps are clipped to the commanded 800 ms capture, including start and end.
        cursor = 0.0
        gaps = []
        overlap = 0.0
        for start, end in windows:
            a, b = np.clip([start, end], 0, HORIZON_MS)
            gaps.append(max(0, a - cursor))
            cursor = max(cursor, b)
            if event:
                overlap += max(
                    0,
                    min(end, event.start_ms + event.duration_ms)
                    - max(start, event.start_ms),
                )
        gaps.append(max(0, HORIZON_MS - cursor))
        count = int(np.ceil(HORIZON_MS / period))
        summaries.append(
            dict(
                field=row["field"],
                fixture=row["fixture"],
                period_ms=period,
                integration_ms=duration,
                returned=len(windows),
                scheduled=count,
                slots_missed=count - len(windows),
                max_blind_gap_ms=max(gaps),
                largest_open_delay_ms=max(
                    (f["open_us"] - f["due_us"]) / 1000 for f in frames
                ),
                overlap_ms=overlap,
                decision=combined_state(states),
                capture_sha256=acceptance.digest(path),
            )
        )
    meta = json.loads((folder / "source.json").read_bytes())
    timings = TIMINGS + ((12.5, 6), (12.5, 7)) if meta.get("buffered") else TIMINGS
    assert {
        (r["period_ms"], r["integration_ms"], r["field"], r["fixture"])
        for r in summaries
    } == {(p, e, f, k) for p, e in timings for f in ("bright", "dim") for k in TESTS}
    acceptance.save(folder / "verified.json", summaries)
    return summaries


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["capture", "verify"])
    p.add_argument("--executable", type=Path)
    p.add_argument("--out", type=Path, default=OUT / "native")
    p.add_argument("--poll-hz", type=int, choices=(200, 1000), default=200)
    p.add_argument("--precompute", action="store_true")
    p.add_argument(
        "--buffered",
        action="store_true",
        help="jumbo ROI, buffered image writes and a one-fifth period lateness budget",
    )
    a = p.parse_args()
    if a.action == "capture":
        if not a.executable:
            p.error("capture requires the ROI loopback executable")
        asyncio.run(run(a.executable, a.out, a.poll_hz, a.precompute, a.buffered))
    verify(a.out)
