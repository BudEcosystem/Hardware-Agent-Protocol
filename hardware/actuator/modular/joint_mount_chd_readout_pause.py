"""Challenge the ROI camera with a delayed read request around a 20 ms specimen slip."""

import argparse
import asyncio
import csv
import json
from pathlib import Path
import time

import numpy as np

from joint_mount_chd_roboflex_trial import acceptance, CASE
from joint_mount_chd_route_trial import evaluate
from joint_mount_chd_shutter_coverage import OUT, Scene
from joint_mount_chd_shutter_native import capture
from joint_mount_chd_shutter_worker import native_camera


async def trial(executable, dest, request, sensor_clock, pause_ms, calibration):
    dest.mkdir()
    scene = Scene(
        "bright",
        live_frames=request["frames"],
        live_dials=request["dials"],
        slip_axis=request["slip_axis"],
    )
    pause = {}
    async with native_camera(executable, sensor_clock=sensor_clock) as cam:
        await cam.transfer(
            1, np.zeros((48, 48), np.uint16), fill_window=lambda a, b: None
        )
        original = cam.transfer

        async def delayed(seq, pixels, *, fill_window):
            if seq == 24:
                pause["start_us"] = time.monotonic_ns() // 1000
                await asyncio.sleep(pause_ms / 1000)
                pause["end_us"] = time.monotonic_ns() // 1000
            return await original(seq, pixels, fill_window=fill_window)

        cam.transfer = delayed
        await capture(
            scene,
            "bright",
            10,
            5,
            cam,
            request["fixture"],
            dest / "native",
            1,
            True,
            True,
        )
    reviewed = evaluate(dest, request, calibration)
    cap = json.loads((dest / "native/capture.json").read_bytes())
    acceptance.save(dest / "pause.json", pause)
    acceptance.save(dest / "review.json", reviewed)
    frames = cap["frames"]
    return dict(
        sensor_clock=sensor_clock,
        pause_ms=pause_ms,
        fixture=request["fixture"],
        frames=len(frames),
        exposures_inside_pause=sum(
            pause["start_us"] <= s["open_us"] and s["close_us"] <= pause["end_us"]
            for s in frames
        ),
        max_readout_lag_ms=max(s["receive_us"] - s["close_us"] for s in frames) / 1000,
        max_pending=max((s.get("sensor_pending", 0) for s in frames)),
        largest_gap_ms=reviewed["largest_gap_ms"],
        guaranteed_peak_px=reviewed["timing"]["guaranteed_peak_px"],
        timing=reviewed["timing"]["accepted"],
        image=reviewed["image_state"],
        accepted=reviewed["accepted"],
    )


async def run(executable, dest):
    source = OUT / "stage-workorders/portable-udp-clean" / CASE / "stage-camera"
    req = json.loads((source / "camera-request.json").read_bytes())
    cal = json.loads((source / "installed-stage-calibration.json").read_bytes())
    dest.mkdir(parents=True, exist_ok=False)
    rows = []
    for delay in (0, 40, 100):
        for fixture in ("clean", "between"):
            for clock in (False, True):
                request = dict(
                    req,
                    knob="stage_x",
                    slip_axis="stage_x",
                    fixture=fixture,
                    spatial_confirmation=True,
                )
                rows.append(
                    await trial(
                        executable,
                        dest / f"{delay}-{fixture}-{int(clock)}",
                        request,
                        clock,
                        delay,
                        cal,
                    )
                )
    with (dest / "results.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
    acceptance.save(
        dest / "inputs.json",
        dict(
            executable_sha256=acceptance.digest(executable),
            request=req,
            calibration_sha256=acceptance.digest(
                source / "installed-stage-calibration.json"
            ),
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("executable", type=Path)
    p.add_argument("out", type=Path)
    a = p.parse_args()
    asyncio.run(run(a.executable, a.out))
