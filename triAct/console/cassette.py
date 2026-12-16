"""Load a dry gauge from reviewed slot 04, survey it, and return it through BHMS."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

import numpy as np

from .micrometer import Calibration, Job, acquisition_directory
from .micrometer_bench import Instrument, bench, write_json
from .slide_loader import CYCLE, GAUGE, LOADER, SLOT, STAGED


async def loader_state(device):
    if LOADER not in device.clients:
        raise ValueError("Connect to a cassette-mode bench")
    reading = (
        await device.clients[LOADER].properties_read(
            LOADER, "transfer_state", fresh=True
        )
    ).observation
    if reading.quality != "valid" or reading.value is None:
        raise RuntimeError("Loader has no valid simulated state")
    return reading.value


async def advance(device, direction, tick):
    return await device.invoke(
        LOADER,
        "advance",
        dict(direction=direction, slide_id=GAUGE, slot_number=4, expected_tick=tick),
    )


async def park(job):
    await job.guard()
    if job.state["objective"] != 10:
        op = await job.device.objective(10)
        job.state = await job.device.observe()
        job.event(
            "move",
            "Index the turret to the 10× transfer position.",
            axis="objective",
            operation=op,
        )
    for key, axis, target, ratio in (
        ("z_um", "focus_fine", 20, 100),
        ("x_um", "stage_x_knob", 1024, 500),
        ("y_um", "stage_y_knob", 1024, 500),
    ):
        for _ in range(4):
            delta = target - job.state[key]
            if abs(delta) <= max(0.45, ratio * job.device.turn_quantum / 2):
                break
            await job.turn(
                axis,
                delta / ratio,
                "Park the microscope against the simulated transfer datum.",
            )
        if abs(target - job.state[key]) > 0.8:
            raise RuntimeError("Encoder did not settle at the transfer datum")


async def transfer(job, direction, current):
    finish = current["tick"] + (STAGED if direction == "load" else CYCLE - STAGED)
    while current["tick"] < finish:
        await job.guard()
        moved, op = await advance(job.device, direction, current["tick"])
        current = await loader_state(job.device)
        if current != moved:
            raise RuntimeError(
                "Loader changed outside this job before checkpoint verification"
            )
        job.event(
            "move",
            f"Transfer frame {current['frame']} · gauge at {current['gauge_owner'].replace('_', ' ')}.",
            axis="loader",
            operation=op,
            loader=current,
            phase=direction,
        )
    return current


async def empty_field(job, label):
    image = await job.capture(label)
    mean, spread = float(np.mean(image)), float(np.std(image))
    # The carriage/slide sensors establish custody. The independent optical check
    # rejects a dark port, clipped exposure, or spatially structured occupied field.
    if job.state["beam_path"] != "camera" or not (
        400 < mean < 3950 and 1 < spread < 30
    ):
        raise RuntimeError(
            "Expected an illuminated, uniform field with the stage clear"
        )
    job.event(
        "decision",
        f"Empty-stage image averages {mean:.1f} sensor counts.",
        phase="transfer",
        frame=job.frame,
    )
    return dict(
        frame=job.frame, mean_counts=round(mean, 3), std_counts=round(spread, 3)
    )


async def confirm_loaded(job, empty):
    image = await job.capture(
        "Check that the etched gauge is visible in the illuminated field."
    )
    mean, spread = float(np.mean(image)), float(np.std(image))
    if not (
        400 < mean < empty["mean_counts"] * 0.98 and spread > empty["std_counts"] * 1.5
    ):
        raise RuntimeError(
            "Loaded-stage image lacks the gauge's expected transmission and spatial contrast"
        )
    return job.frame


def run_cassette_job(
    run_dir, emit, *, seed=7, cancel=None, calibration_dir=None, bench_manifest=None
):
    """Same callback and result contract as the preloaded survey, with tracked cassette transfer."""
    root = Path(run_dir).resolve()

    async def perform(desc):
        async with Instrument.connect(desc) as device:
            memory = Calibration(
                calibration_dir or root.parent / "calibrations",
                await device.fingerprint(),
            )
            job = Job(device, root, emit, cancel, memory)
            state = await loader_state(device)
            if state["tick"] % CYCLE != 0 or state["gauge_owner"] != SLOT:
                raise RuntimeError(
                    "A complete cycle starts parked with gauge in slot 04; inspect the saved cursor"
                )
            job.event(
                "status",
                "Cassette contains the registered gauge in slot 04.",
                status="running",
                loader=state,
            )
            await park(job)
            before = await empty_field(
                job, "Check the empty stage before retrieving slot 04."
            )
            loaded = await transfer(job, "load", state)
            if loaded["stage"] != GAUGE or loaded["gripper"] or loaded["slots"][3]:
                raise RuntimeError("Loader did not release the gauge onto the stage")
            loaded_field = await confirm_loaded(job, before)
            measurement = await job.run(publish=False)
            job.event(
                "decision",
                "Three focused observations agree. Return the gauge to its original slot.",
                phase="return",
            )
            await park(job)
            returned = await transfer(job, "return", loaded)
            if (
                returned["slots"] != state["slots"]
                or returned["stage"]
                or returned["gripper"]
            ):
                raise RuntimeError(
                    "Returned inventory does not match the starting inventory"
                )
            after = await empty_field(
                job, "Check the empty stage after the gauge returns to slot 04."
            )
            measurement["transfer"] = dict(
                slide_id=GAUGE,
                slot=4,
                design_sha256=returned["design_sha256"],
                start_tick=state["tick"],
                end_tick=returned["tick"],
                final_owner=returned["gauge_owner"],
                empty_before=before,
                loaded_frame=loaded_field,
                empty_after=after,
                terminal_state=dict(job.state),
            )
            write_json(root / "measurement.json", measurement)
            job.event(
                "measurement",
                f"Gauge returned to slot 04. Ring spacing {measurement['value']:.2f} ± {measurement['uncertainty']:.2f} µm.",
                **measurement,
            )
            return measurement

    async def main():
        if bench_manifest:
            return await perform(json.loads(Path(bench_manifest).read_text()))
        async with bench(root, seed, cassette=True) as desc:
            return await perform(desc)

    with acquisition_directory(root):
        return asyncio.run(main())


def cli():
    ap = argparse.ArgumentParser(description=__doc__)
    cmds = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "serve"):
        p = cmds.add_parser(name)
        p.add_argument("directory", type=Path)
        p.add_argument("--seed", type=int, default=7)
        if name == "run":
            p.add_argument("--bench-manifest", type=Path)
            p.add_argument("--calibration-dir", type=Path)
        else:
            p.add_argument("--resume-state", type=Path)
    for name in ("state", "advance"):
        p = cmds.add_parser(name)
        p.add_argument("manifest", type=Path)
        if name == "advance":
            p.add_argument("direction", choices=("load", "return"))
            p.add_argument("expected_tick", type=int)
    args = ap.parse_args()
    if args.cmd == "run":
        args.directory.mkdir(parents=True, exist_ok=True)
        with (args.directory / "events.jsonl").open("x", buffering=1) as log:
            result = run_cassette_job(
                args.directory,
                lambda e: log.write(json.dumps(e, ensure_ascii=False) + "\n"),
                seed=args.seed,
                bench_manifest=args.bench_manifest,
                calibration_dir=args.calibration_dir,
            )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    async def operate():
        if args.cmd == "serve":
            async with bench(
                args.directory, args.seed, cassette=True, resume=args.resume_state
            ) as desc:
                print(json.dumps(desc), flush=True)
                await asyncio.Event().wait()
        else:
            async with Instrument.connect(
                json.loads(args.manifest.read_text())
            ) as device:
                reply = (
                    (await advance(device, args.direction, args.expected_tick))[0]
                    if args.cmd == "advance"
                    else await loader_state(device)
                )
                print(json.dumps(reply, indent=2))

    try:
        asyncio.run(operate())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    cli()
