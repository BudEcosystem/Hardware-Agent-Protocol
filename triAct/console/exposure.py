"""Recover an occluded and dim geometric gauge field using its camera pixels."""

import argparse
import asyncio
import json
from pathlib import Path

import numpy as np

from .micrometer import Calibration, Job, acquisition_directory
from .micrometer_bench import Instrument, bench, write_json
from .micrometer_vision import dark_mask, observe


def contrast(image, pedestal):
    """Michelson contrast between the thresholded etched dark marks and bright field."""
    dark = dark_mask(image)
    if not np.any(dark) or not np.any(~dark):
        raise ValueError("Both marks and field are needed to measure contrast")
    bright = float(np.median(image[~dark])) - pedestal
    etched = float(np.median(image[dark])) - pedestal
    if bright <= etched or bright + etched <= 0:
        raise ValueError("Unusable mark/background contrast")
    return (bright - etched) / (bright + etched)


async def adjust(job, control, value, reason):
    await job.guard()
    op = await job.device.set_optic(control, value)
    job.state = await job.device.observe()
    job.event("move", reason, axis=control, operation=op)


def run_exposure_demo(run_dir, emit, *, seed=7, cancel=None):
    root = Path(run_dir).resolve()

    async def main():
        async with (
            bench(root, seed) as manifest,
            Instrument.connect(manifest) as device,
        ):
            memory = Calibration(
                root.parent / "calibrations", await device.fingerprint()
            )
            job = Job(device, root, emit, cancel, memory)
            await job.guard()
            reference = await job.autofocus(True)
            ref_view = observe(reference)
            ref_frame = job.frame
            await adjust(job, "brightness_pct", 12, "Set up a dim reference field.")
            await adjust(
                job,
                "beam_path",
                "ocular",
                "Set the selector to the ocular-only detent for the recovery trial.",
            )
            dark = await job.capture("Test the photo port before recovery.")
            pedestal = float(np.median(dark))
            if float(np.std(dark)) > 20 or pedestal > 300:
                raise RuntimeError(
                    "Ocular-only detent did not produce a dark camera field"
                )
            if job.state["beam_path"] != "ocular":
                raise RuntimeError(
                    "Dark camera field has no confirmed path-selection cause"
                )
            dark_frame = job.frame
            job.event(
                "decision",
                f"Camera field is uniform near {pedestal:.0f} counts and the selector reports ocular-only. Open the photo port.",
            )
            await adjust(job, "beam_path", "camera", "Route the field to the camera.")
            target, tolerance = 2450, 75
            steps = []
            for _ in range(6):
                image = await job.capture(
                    "Observe the transmitted field at fixed camera exposure."
                )
                median = float(np.median(image))
                steps.append(
                    dict(
                        brightness_pct=job.state["brightness_pct"],
                        median_counts=median,
                        frame=job.frame,
                    )
                )
                if abs(median - target) <= tolerance:
                    break
                if median < pedestal + 50:
                    raise RuntimeError(
                        "Light did not reach the camera after selecting the photo port"
                    )
                ratio = (target - pedestal) / (median - pedestal)
                lamp = round(
                    float(
                        np.clip(
                            job.state["brightness_pct"] * np.clip(ratio, 0.5, 2), 0, 100
                        )
                    ),
                    3,
                )
                job.event(
                    "decision",
                    f"Field median is {median:.0f} counts; target is {target} ± {tolerance}. Adjust the lamp to {lamp:.1f}%.",
                )
                await adjust(
                    job, "brightness_pct", lamp, "Correct the measured field exposure."
                )
            else:
                raise RuntimeError("Lamp travel did not reach the target exposure")
            view = observe(image)
            observed_contrast = contrast(image, pedestal)
            nominal_contrast = contrast(reference, pedestal)
            if (
                observed_contrast < 0.9 * nominal_contrast
                or abs(view["spacing_px"] - ref_view["spacing_px"]) > 1
                or abs(view["pitch_px"] - ref_view["pitch_px"]) > 0.25
            ):
                raise RuntimeError(
                    "Restored field failed the etched-feature quality check"
                )
            result = dict(
                reference_frame=ref_frame,
                blocked_frame=dark_frame,
                dark_counts=pedestal,
                target_counts=target,
                tolerance_counts=tolerance,
                steps=steps,
                final_frame=job.frame,
                final_state=job.state,
                reference_contrast=round(nominal_contrast, 4),
                final_contrast=round(observed_contrast, 4),
                reference_ring_spacing_px=round(ref_view["spacing_px"], 3),
                final_ring_spacing_px=round(view["spacing_px"], 3),
                reference_pitch_px=round(ref_view["pitch_px"], 3),
                final_pitch_px=round(view["pitch_px"], 3),
            )
            job.event(
                "status",
                f"Restored field measured {median:.0f} counts with mark contrast {observed_contrast:.3f}.",
                status="complete",
                frame=job.frame,
            )
            write_json(root / "exposure.json", result)
            return result

    with acquisition_directory(root):
        return asyncio.run(main())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    args.directory.mkdir(exist_ok=True, parents=True)
    with (args.directory / "events.jsonl").open("x", buffering=1) as log:
        result = run_exposure_demo(
            args.directory,
            lambda e: log.write(json.dumps(e, ensure_ascii=False) + "\n"),
            seed=args.seed,
        )
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
