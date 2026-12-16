"""An image-guided stage micrometer job and independently operable BHMS simulation."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
from pathlib import Path
import shutil
from typing import Callable

import numpy as np
from PIL import Image

if __package__:
    from .micrometer_bench import Instrument, PITCH_UM, REFERENCE, bench, write_json
    from .micrometer_vision import focus_score, observe
else:
    from micrometer_bench import Instrument, PITCH_UM, REFERENCE, bench, write_json
    from micrometer_vision import focus_score, observe


class JobCancelled(RuntimeError):
    """No further commands are issued after cancellation is observed."""


class Calibration:
    def __init__(self, directory, fingerprint):
        self.path = Path(directory) / f"{fingerprint}.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fingerprint = fingerprint

    @contextmanager
    def locked(self):
        with self.path.with_suffix(".lock").open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def read(self):
        if not self.path.exists():
            return {"revision": 0, "generation": 0, "fingerprint": self.fingerprint}
        record = json.loads(self.path.read_text())
        if record.get("fingerprint") != self.fingerprint:
            raise ValueError("Calibration identity mismatch")
        return record

    def invalidate(self, reason):
        with self.locked():
            old = self.read()
            # Manual reposition invalidates knob registration and absolute recall.
            # Optical scale survives with unchanged camera/objective and a fresh ruler check.
            write_json(
                self.path,
                {
                    "revision": old["revision"] + 1,
                    "generation": old.get("generation", 0) + 1,
                    "fingerprint": self.fingerprint,
                    "scales": old.get("scales", {}),
                    "invalidated": reason,
                },
            )

    def save(self, expected, fields):
        with self.locked():
            current = self.read()
            if current.get("generation", 0) != expected.get("generation", 0):
                raise RuntimeError("Manual movement invalidated this acquisition")
            if current["revision"] != expected["revision"]:
                return False  # A concurrent run already saved a fresh registration.
            write_json(
                self.path,
                {
                    "revision": expected["revision"] + 1,
                    "generation": expected.get("generation", 0),
                    "fingerprint": self.fingerprint,
                    **fields,
                },
            )
            return True


class Job:
    def __init__(self, device, directory, emit, cancel, memory):
        self.device = device
        self.dir = directory
        self.emit = emit
        self.cancel = cancel
        self.memory = memory
        self.seq = 0
        self.frame = None
        self.state = {}
        self.record = {}
        self.scales = {}
        self.frame_ids = set()
        self.stage_matrix = None
        self.survey_optics_revision = None
        if hasattr(device, "turret_event"):
            device.turret_event = self.turret_stop

    def turret_stop(self, stop):
        state = (
            f"the reader sees {stop['observed']}×"
            if stop["observed"]
            else "the barrel is between seats"
        )
        self.event(
            "turret",
            f"AX05 moved {stop['pulses']:+d} pulses for {stop['reason']}. At {stop['position']} pulses, {state}.",
            pod_axis="AX05",
            **stop,
        )

    def event(self, kind, message, **data):
        self.seq += 1
        self.emit(
            {
                "seq": self.seq,
                "kind": kind,
                "message": message,
                "state": dict(self.state),
                **data,
            }
        )

    async def guard(self):
        if self.cancel and self.cancel():
            raise JobCancelled("Run cancelled at a command boundary.")
        if self.record and self.memory.read().get("generation", 0) != self.record.get(
            "generation", 0
        ):
            raise RuntimeError("Manual movement invalidated this acquisition")
        current = await self.device.observe()
        if (
            self.state and current["optics_revision"] != self.state["optics_revision"]
        ) or (
            self.survey_optics_revision is not None
            and current["optics_revision"] != self.survey_optics_revision
        ):
            self.event(
                "status",
                "Optical controls changed outside this acquisition. A fresh set of exposures is required.",
                status="invalidated",
            )
            raise RuntimeError(
                "Uncommanded optical change invalidated the exposure series"
            )
        if self.state and (
            current["objective"] != self.state["objective"]
            or any(
                abs(current[k] - self.state[k]) > 1.25 for k in ("x_um", "y_um", "z_um")
            )
        ):
            self.memory.invalidate("Unexpected stage, focus or objective movement")
            self.event(
                "status",
                "Measured pose changed without a job command. Registration invalidated.",
                status="invalidated",
            )
            raise RuntimeError(
                "Unexpected manual movement: reacquire knob registration"
            )
        self.state.update(current)

    async def turn(self, knob, rev, reason):
        await self.guard()
        op = await self.device.turn(knob, rev)
        self.state = await self.device.observe()
        self.event(
            "move",
            reason,
            axis=knob,
            revolutions=round(rev, 6),
            operation=op,
            evidence="Command reported by actuator; simulated encoders independently read after motion.",
        )

    async def capture(self, label):
        await self.guard()
        fid, pixels, op = await self.device.snap()
        if fid in self.frame_ids:
            raise RuntimeError("Duplicate camera frame")
        self.frame_ids.add(fid)
        raw = Path("raw") / (fid + ".npy")
        source = Path(self.device.descriptor["raw_frames"]) / raw.name
        if source.resolve() != (self.dir / raw).resolve():
            (self.dir / raw.parent).mkdir(exist_ok=True)
            shutil.copyfile(source, self.dir / raw)
        relative = Path("frames") / (fid + ".png")
        self.frame = relative.as_posix()
        file = self.dir / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(
            np.rint(pixels.astype(float) * 255 / 4095).astype(np.uint8)
        ).save(file)
        await self.guard()
        self.state["sharpness"] = round(focus_score(pixels), 3)
        self.event(
            "frame",
            label,
            frame=self.frame,
            frame_id=fid,
            raw_frame=raw.as_posix(),
            pixel_sha256=hashlib.sha256(pixels.tobytes()).hexdigest(),
            operation=op,
            sharpness=self.state["sharpness"],
            median_counts=float(np.median(pixels)),
            saturated_fraction=round(float(np.mean(pixels == 4095)), 6),
            width=pixels.shape[1],
            height=pixels.shape[0],
        )
        return pixels

    async def focus_to(self, z):
        # A starting gear ratio determines the bounded jog, while the axis encoder
        # closes the command. The metric that selects a focal plane comes from pixels.
        for _ in range(3):
            remaining = z - self.state["z_um"]
            if abs(remaining) < 0.42:
                return
            await self.turn(
                "focus_fine", remaining / 100, f"Jog fine focus toward {z:.1f} µm."
            )
        if abs(z - self.state["z_um"]) > 0.65:
            raise RuntimeError("Focus encoder did not settle")

    async def autofocus(self, coarse):
        center = self.state["z_um"]
        positions = (
            list(range(20, 66, 7))
            if coarse
            else [center + d for d in (-4, -2, 0, 2, 4)]
        )
        self.event(
            "decision",
            "Sample focus planes and rank their camera images by mean squared gradient.",
            phase="focus",
            positions_um=[round(z, 2) for z in positions],
        )

        async def series(values):
            data = []
            for z in values:
                await self.focus_to(float(z))
                await self.capture(f"Focus sample at {self.state['z_um']:.1f} µm.")
                data.append((self.state["z_um"], self.state["sharpness"], self.frame))
            return data

        data = await series(positions)
        best = max(range(len(data)), key=lambda i: data[i][1])
        if best in (0, len(data) - 1) or data[best][1] < 1.08 * min(v[1] for v in data):
            raise RuntimeError("No interior optical focus peak in the bounded scan")
        if coarse:
            local = await series([data[best][0] + d for d in (-4, -2, 0, 2, 4)])
            candidate = max(data + local, key=lambda item: item[1])
        else:
            candidate = data[best]
        self.event(
            "decision",
            f"The sharpest sampled image scored {candidate[1]:.0f}. Return to its measured focus.",
            phase="focus",
            selected_frame=candidate[2],
            selected_z_um=round(candidate[0], 3),
        )
        await self.focus_to(candidate[0])
        return await self.capture("Acquire the reference pattern at selected focus.")

    async def scene(self, message):
        pixels = await self.capture(message)
        return observe(pixels)

    async def probe(self, axis, amount, before):
        await self.turn(
            axis,
            amount,
            "Probe one manual stage control and observe the resulting image shift.",
        )
        after = await self.scene("Register the etched ring pair after the probe.")
        delta = np.array(after["center_px"]) - before["center_px"]
        return after, delta / amount

    async def register(self, before):
        saved = self.record.get("stage_matrix_10x")
        if saved is not None:
            proposed = np.array(saved)
            if (
                proposed.shape == (2, 2)
                and np.isfinite(proposed).all()
                and np.linalg.cond(proposed) < 5
            ):
                self.event(
                    "decision",
                    "Check the stored stage mapping against a new image after moving both knobs.",
                    phase="calibration",
                    calibration_revision=self.record["revision"],
                )
                probe = np.array([0.025, 0.03])
                origin = np.asarray(before["center_px"])
                for axis, step in zip(("stage_x_knob", "stage_y_knob"), probe):
                    await self.turn(
                        axis,
                        float(step),
                        "Witness both axes of the saved registration.",
                    )
                before = await self.scene(
                    "Verify the combined image shift against the stored registration."
                )
                measured = np.asarray(before["center_px"]) - origin
                predicted = proposed @ probe
                if np.all(
                    np.abs(measured - predicted)
                    < np.maximum(1.5, 0.12 * np.abs(predicted))
                ):
                    self.stage_matrix = proposed
                    self.event(
                        "status",
                        "Stored stage mapping matched the witnessed image displacement.",
                        calibration="reused",
                    )
                    return before
                self.event(
                    "decision",
                    "The stored mapping failed its displacement check. Measure both stage axes again.",
                )
        self.event(
            "decision",
            "Measure image displacement per revolution independently for the X and Y knobs.",
            phase="calibration",
        )
        cols = []
        for axis in ("stage_x_knob", "stage_y_knob"):
            before, col = await self.probe(axis, 0.04, before)
            cols.append(col)
        self.stage_matrix = np.column_stack(cols)
        if (
            not np.isfinite(self.stage_matrix).all()
            or np.linalg.cond(self.stage_matrix) > 5
        ):
            raise RuntimeError("Image registration produced a singular stage mapping")
        return before

    async def center(self, view, matrix, *, target=(128, 128), tolerance=3):
        for iteration in range(5):
            error = np.asarray(view["center_px"]) - target
            magnitude = float(np.linalg.norm(error))
            self.event(
                "decision",
                f"Ring midpoint is {magnitude:.1f} pixels from the target position.",
                target_px=list(target),
                phase="navigation",
                center_px=view["center_px"],
                error_px=round(magnitude, 3),
            )
            if magnitude <= tolerance:
                return view
            delta = np.linalg.solve(matrix, -error)
            if max(abs(delta)) > 0.45:
                raise RuntimeError(
                    "Image correction exceeds the permitted single-field move"
                )
            for axis, movement in zip(("stage_x_knob", "stage_y_knob"), delta):
                if abs(movement) > max(0.001, self.device.turn_quantum / 2):
                    await self.turn(
                        axis,
                        float(movement),
                        "Translate the field using the observed registration.",
                    )
            view = await self.scene("Confirm recentering from a new exposure.")
        raise RuntimeError("Image-guided centering did not converge")

    async def run(self, *, publish=True, measure_magnification=20):
        self.record = self.memory.read()
        await self.guard()
        if any(self.state[k] != v for k, v in self.device.profile_optics.items()):
            raise RuntimeError(
                "Optical settings changed after calibration profile selection"
            )
        self.survey_optics_revision = self.state["optics_revision"]
        self.event(
            "status",
            "BHMS camera and manual rotary actuators connected.",
            status="running",
            reference=REFERENCE,
            calibration_revision=self.record["revision"],
        )
        previous = self.record.get("pose")
        if self.record.get("invalidated"):
            self.event(
                "status",
                "Manual adjustment cleared the previous pose and drive mapping. Reacquire both stage axes.",
                calibration="invalidated",
            )
        if previous:
            self.event(
                "status",
                "The simulated bench has restarted. Acquire a new pose reference."
                if self.record.get("boot_id") != self.device.epoch
                else "Checking current encoder pose before calibration reuse.",
                calibration="pose_referenced",
            )
            if self.record.get("boot_id") == self.device.epoch and any(
                abs(self.state[k] - previous[k]) > 1.25
                for k in ("x_um", "y_um", "z_um")
            ):
                self.memory.invalidate("Manual movement since previous acquisition")
                self.record = self.memory.read()
                self.event(
                    "status",
                    "Manual displacement detected. Stage mapping will be remeasured.",
                    calibration="invalidated",
                )
        if self.state["objective"] != 10:
            op = await self.device.objective(10)
            self.state = await self.device.observe()
            self.event(
                "move",
                "Select 10× for the alignment field.",
                operation=op,
                axis="objective",
            )
        px = await self.autofocus(True)
        obs = observe(px)
        wide_pitch = obs["pitch_px"]
        self.scales["10"] = PITCH_UM / wide_pitch
        obs = await self.register(obs)
        if measure_magnification == 40:
            # Place the rings slightly below center so that the 10 µm reference
            # ruling 30 µm above them remains inside the smaller overview.
            await self.center(
                obs, self.stage_matrix, target=(127.5, 131.5), tolerance=1.6
            )
        else:
            await self.center(obs, self.stage_matrix)

        async def select_and_focus(mag):
            await self.guard()
            op = await self.device.objective(mag)
            self.state = await self.device.observe()
            self.event(
                "move",
                f"Index the objective turret to {mag}×.",
                operation=op,
                axis="objective",
            )
            return await self.autofocus(False)

        mag = measure_magnification
        self.event(
            "decision",
            f"The ring pair is centered. Switch to {mag}× and refocus before measuring.",
            phase="objective",
        )
        px = await select_and_focus(mag)
        try:
            obs = observe(px)
        except ValueError as exc:
            if mag != 40:
                raise
            self.event(
                "decision",
                f"The 40× field cannot resolve both complete rings and their ruling ({exc}). Measure them together at 10×.",
                phase="objective",
            )
            mag = 10
            obs = observe(await select_and_focus(mag))
        key = str(mag)
        obs = await self.center(
            obs,
            self.stage_matrix * (obs["pitch_px"] / wide_pitch),
            target=(127.5, 143.5) if mag == 40 else (128, 128),
        )
        observations = [obs]
        for i in (2, 3):
            observations.append(
                await self.scene(f"Acquire measurement replicate {i} of 3.")
            )
        scales = [PITCH_UM / o["pitch_px"] for o in observations]
        self.scales[key] = float(np.mean(scales))
        old = self.record.get("scales", {}).get(key)
        if old is not None:
            compatible = abs(old / self.scales[key] - 1) < 0.035
            self.event(
                "status",
                f"Previous {mag}× scale agrees with the fresh ruling."
                if compatible
                else f"The {mag}× ruling disagrees with stored scale. Use the new calibration.",
                calibration="scale_checked",
                prior_um_per_px=old,
            )
        values = [o["spacing_px"] * s for o, s in zip(observations, scales)]
        value = float(np.mean(values))
        div = min(o["divisions"] for o in observations)
        u_endpoint = self.scales[key] / math.sqrt(6)
        residual = max(o["residual_px"] for o in observations)
        u_scale = (
            value
            / (div * PITCH_UM)
            * math.hypot(u_endpoint, residual * self.scales[key])
        )
        u_repeat = float(np.std(values, ddof=1) / math.sqrt(3))
        uncertainty = math.sqrt(u_endpoint**2 + u_scale**2 + u_repeat**2)
        result = {
            "feature": "fiducial spacing",
            "value": round(value, 3),
            "uncertainty": round(uncertainty, 3),
            "unit": "µm",
            "um_per_px": round(self.scales[key], 6),
            "pitch_px": round(obs["pitch_px"], 4),
            "reference_pitch_um": PITCH_UM,
            "observed_divisions": div,
            "rings_px": obs["rings_px"],
            "replicates_um": [round(v, 4) for v in values],
            "uncertainty_components_um": {
                "ring_endpoints": round(u_endpoint, 5),
                "ruler_scale": round(u_scale, 5),
                "repeatability": round(u_repeat, 5),
            },
            "uncertainty_model": "One standard uncertainty; pixel endpoint quantization, ruler interval fit and repeatability. Simulated reference pitch treated as exact.",
            "frame": self.frame,
            "measurement_state": dict(self.state),
            "calibration_fingerprint": self.memory.fingerprint,
        }
        await self.guard()
        result["calibration_saved"] = self.memory.save(
            self.record,
            {
                "scales": self.scales,
                "stage_matrix_10x": self.stage_matrix.tolist(),
                "pose": self.state if publish else None,
                "boot_id": self.device.epoch,
                "reference": REFERENCE,
            },
        )
        if publish:
            self.event(
                "measurement",
                f"Etched ring centers are {value:.2f} ± {uncertainty:.2f} µm apart.",
                **result,
            )
            write_json(self.dir / "measurement.json", result)
        return result


@contextmanager
def acquisition_directory(run_dir):
    run_dir.mkdir(parents=True, exist_ok=True)
    with (run_dir / ".acquisition.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise FileExistsError(
                "A job is already acquiring into this directory"
            ) from exc
        if any(
            (run_dir / name).exists()
            for name in (
                "raw",
                "frames",
                "bench.json",
                "measurement.json",
                "loader-state.json",
            )
        ):
            raise FileExistsError(
                "Run directory already contains acquisition artifacts"
            )
        yield


def run_job(
    run_dir: Path,
    emit: Callable,
    *,
    seed: int = 7,
    cancel: Callable | None = None,
    calibration_dir: Path | None = None,
    bench_manifest: Path | None = None,
):
    """Acquire a geometric measurement. Caller owns event persistence and presentation."""
    run_dir = Path(run_dir).resolve()

    async def perform(desc):
        async with Instrument.connect(desc) as device:
            memory = Calibration(
                calibration_dir or run_dir.parent / "calibrations",
                await device.fingerprint(),
            )
            return await Job(device, run_dir, emit, cancel, memory).run()

    async def main():
        if bench_manifest:
            return await perform(json.loads(Path(bench_manifest).read_text()))
        async with bench(run_dir, seed) as desc:
            return await perform(desc)

    with acquisition_directory(run_dir):
        return asyncio.run(main())


async def command(args):
    if args.cmd == "serve":
        async with bench(Path(args.directory), args.seed) as desc:
            print(json.dumps(desc), flush=True)
            await asyncio.Event().wait()
    else:
        desc = json.loads(Path(args.manifest).read_text())
        async with Instrument.connect(desc) as device:
            if args.action == "read":
                reply = await device.observe()
            elif args.action == "describe":
                reply = {
                    d: (await c.devices_describe(d)).description.model_dump(
                        mode="json", by_alias=True
                    )
                    for d, c in device.clients.items()
                }
            elif args.action == "optic":
                value = args.value if args.control == "beam_path" else float(args.value)
                reply = await device.set_optic(args.control, value)
            elif args.action == "objective":
                reply = await device.objective(args.magnification)
            elif args.action == "snap":
                fid, pixels, op = await device.snap()
                reply = {
                    "frame_id": fid,
                    "pixels": str(Path(desc["raw_frames"]) / (fid + ".npy")),
                    "shape": list(pixels.shape),
                    "operation": op,
                }
            else:
                memory = Calibration(
                    Path(args.calibration_dir), await device.fingerprint()
                )
                if args.action == "jog":
                    memory.invalidate("Operator jog or fixture adjustment")
                    reply = await device.turn(args.axis, args.revolutions)
                else:
                    memory.invalidate("Manual movement declared by operator")
                    reply = {"calibration": "pose and drive mapping invalidated"}
            print(json.dumps(reply, indent=2))


def cli():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("directory", type=Path)
    run.add_argument("--seed", type=int, default=7)
    run.add_argument("--calibration-dir", type=Path)
    run.add_argument("--bench-manifest", type=Path)
    serve = sub.add_parser("serve")
    serve.add_argument("directory")
    serve.add_argument("--seed", type=int, default=7)
    client = sub.add_parser("control")
    client.add_argument("manifest")
    ctrl = client.add_subparsers(dest="action", required=True)
    for name in ("read", "describe", "snap"):
        ctrl.add_parser(name)
    objective = ctrl.add_parser("objective")
    objective.add_argument("magnification", type=int, choices=(10, 20))
    optic = ctrl.add_parser("optic")
    optic.add_argument(
        "control", choices=("brightness_pct", "iris_pct", "beam_path", "condenser_mm")
    )
    optic.add_argument("value")
    jog = ctrl.add_parser("jog")
    jog.add_argument("axis")
    jog.add_argument("revolutions", type=float)
    for child in (jog, ctrl.add_parser("mark-manual")):
        child.add_argument("--calibration-dir", type=Path, required=True)
    args = ap.parse_args()
    if args.cmd == "run":
        args.directory.mkdir(parents=True, exist_ok=True)
        with (args.directory / "events.jsonl").open("x") as log:

            def record(ev):
                log.write(json.dumps(ev, ensure_ascii=False) + "\n")
                log.flush()

            result = run_job(
                args.directory,
                record,
                seed=args.seed,
                calibration_dir=args.calibration_dir,
                bench_manifest=args.bench_manifest,
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        try:
            asyncio.run(command(args))
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    cli()
