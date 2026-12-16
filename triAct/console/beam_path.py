"""Challenge the camera-port response at the two commissioned AX08 selector detents."""

import asyncio
from copy import deepcopy
import math

import numpy as np
from triAct.camera.owner import advanced
from .camera_focus import CAMERA_FIELDS, native_photosites
from .field_optics import BARREL_FIELDS, matches_field
from .focus_home import compact, digest
from .optical_quality import (
    measure_target_quality,
    summarize_target_quality,
    target_correlation,
)
from .stage_registration import stage_scope

AXIS = "AX08"
STILL = {"AX01", "AX02", "AX03", "AX04", "AX06", "AX07", "AX09"}
MATRIX = {"RGGB", "BGGR", "GRBG", "GBRG"}


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def profiles(config, axes):
    if set(axes) != {f"AX{i:02}" for i in range(1, 10)}:
        raise ValueError("Register all nine spindles for the selector challenge.")
    marks = axes[AXIS].get("settings", {})
    if not {"ocular", "camera"} <= marks.keys() or marks["ocular"] == marks["camera"]:
        raise ValueError("Register separate camera and ocular spindle detents.")
    entries = config if isinstance(config, list) else [config]
    ids = set()
    for p in entries:
        if not isinstance(p, dict):
            raise ValueError("Supply the measured selector qualification.")
        for k in ("qualification_id", "dark_calibration_id", "camera_id", "serial"):
            if not isinstance(p.get(k), str) or not p[k].strip():
                raise ValueError(f"Supply the selector {k}.")
        if p["qualification_id"] in ids:
            raise ValueError("Duplicate selector qualification ID.")
        ids.add(p["qualification_id"])
        slides = p.get("slide_ids")
        if (
            not isinstance(slides, list)
            or not slides
            or any(not isinstance(s, str) or not s.strip() for s in slides)
            or len(slides) != len(set(slides))
        ):
            raise ValueError("Supply the registered target slide identifiers.")
        lens = p.get("dry_objective")
        if (
            type(lens) is not int
            or lens not in (4, 10, 20, 40)
            or str(lens) not in axes["AX05"].get("settings", {})
        ):
            raise ValueError("Register the dry objective for this target.")
        windows = p.get("stationary_windows")
        if (
            not isinstance(windows, dict)
            or set(windows) != STILL
            or any(
                not isinstance(w, list)
                or len(w) != 2
                or any(type(n) is not int for n in w)
                or w[0] > w[1]
                for w in windows.values()
            )
        ):
            raise ValueError("Qualify all seven nonmoving spindle intervals.")
        if type(p.get("settle_ms")) is not int or not 0 <= p["settle_ms"] <= 60000:
            raise ValueError(
                "Supply the measured detent settling time in milliseconds."
            )
        if (
            type(p.get("valid_bits")) is not int
            or p["valid_bits"] not in (8, 10, 12, 14, 16)
            or p.get("fourcc") not in MATRIX | {"YYYY"}
        ):
            raise ValueError(
                "Register the native camera format used to measure dark offset."
            )
        if (
            type(p.get("resolution_index")) is not int
            or p["resolution_index"] < 0
            or any(type(p.get(k)) is not int or p[k] < 32 for k in ("width", "height"))
        ):
            raise ValueError(
                "Bind the dark calibration to its native camera resolution."
            )
        if any(
            type(p.get(k)) is not int or p[k] <= 0 for k in ("exposure_us", "gain_pct")
        ):
            raise ValueError(
                "Register the measured exposure and gain for the dark calibration."
            )
        black = p.get("black_counts")
        span = 2 ** p["valid_bits"] - 1
        error = p.get("dark_uncertainty_counts")
        if (
            not finite(error)
            or not 0 < error < span
            or not isinstance(black, list)
            or len(black) != (1 if p["fourcc"] == "YYYY" else 4)
            or any(not finite(n) or not 0 <= n < span - error for n in black)
        ):
            raise ValueError(
                "Register sensor black level for each native phase and its measurement bound in counts."
            )
        fields = (
            "min_camera_signal_fraction",
            "near_dark_ratio",
            "max_repeat_fraction",
            "max_return_fraction",
        )
        if any(not finite(p.get(k)) or not 0 < p[k] < 1 for k in fields):
            raise ValueError(
                "Supply the commissioned minimum camera signal and optical tolerances."
            )
        band = p.get("ocular_ratio_range")
        if (
            not isinstance(band, list)
            or len(band) != 2
            or not all(finite(v) for v in band)
            or not 0 <= band[0] < band[1] < 1
            or not (band[1] <= p["near_dark_ratio"] or band[0] > p["near_dark_ratio"])
        ):
            raise ValueError(
                "Register a dark or distinctly transmitting ocular range strictly below the camera level."
            )
    if not entries:
        raise ValueError("Register a target for the selector challenge.")
    return entries


def extract(path, meta, cfg):
    data, span, roi = native_photosites(path, meta)
    fields = (
        "camera_id",
        "serial",
        "width",
        "height",
        "resolution_index",
        "fourcc",
        "valid_bits",
        "exposure_us",
        "gain_pct",
    )
    if any(meta[k] != cfg[k] for k in fields):
        raise RuntimeError(
            "The sensor format, exposure or gain does not match the dark calibration."
        )
    phases = (
        [data]
        if meta["fourcc"] == "YYYY"
        else [data[i::2, j::2] for i in (0, 1) for j in (0, 1)]
    )
    # Native medians guard the net transmission. Independent edge shape distinguishes a
    # registered optical field from a similarly bright flat source.
    return dict(
        medians_counts=[float(np.median(x)) for x in phases],
        roi=roi,
        bright_counts=[float(np.percentile(x, 99)) for x in phases],
        peak_white_clip=max(float(np.mean(x >= 0.995 * span)) for x in phases),
        quality=measure_target_quality(path, meta),
    )


def classify(cfg, phases):
    first, ocular, last = phases
    result = {}

    def finish(finding, detail, success=False):
        return dict(
            **result,
            status="confirmed" if success else "inconclusive",
            finding=finding,
            detail=detail,
        )

    quality = [
        summarize_target_quality([a["quality"] for a in phase]) for phase in phases
    ]
    result["ruled_field_repeats"] = quality
    c0, oc, c1 = [np.asarray([x["medians_counts"] for x in phase]) for phase in phases]
    cameras = np.vstack((c0, c1))
    black = np.array(cfg["black_counts"])
    err = cfg["dark_uncertainty_counts"]
    floor = cameras.min(0) - black - err
    ceiling = cameras.max(0) - black + err
    span = 2 ** cfg["valid_bits"] - 1
    signal_floor = cfg["min_camera_signal_fraction"] * span
    if np.any(floor < signal_floor):
        if np.all(c0.min(0) - black - err >= signal_floor):
            return finish(
                "camera_return_signal_low",
                "The camera field was bright initially but did not return at usable strength.",
            )
        return finish(
            "camera_signal_low",
            "The initial camera detent had too little field signal. Inspect the camera path, target and lamp.",
        )
    if np.any(oc.min(0) < black - err):
        return finish(
            "below_calibrated_dark",
            "An ocular-detent phase fell below the matched dark calibration. The offset or readout needs inspection.",
        )
    if max(a["peak_white_clip"] for phase in phases for a in phase) > 0.01:
        return finish(
            "sensor_clipped",
            "A native phase saturated. The calibrated port ratio is unavailable.",
        )
    if any(not quality[i]["accepted"] for i in (0, 2)):
        return finish(
            "camera_target_unresolved",
            "Both camera visits must resolve repeatable rulings on the loaded target.",
        )
    same = min(target_correlation(first[0]["quality"], a["quality"]) for a in last)
    result["camera_return_field_correlation"] = same
    return_error = float(np.max(abs(c0.mean(0) - c1.mean(0)) / floor))
    result["camera_return_relative_error"] = return_error
    if same < 0.90 or return_error > cfg["max_return_fraction"]:
        return finish(
            "camera_return_changed",
            "The final camera detent did not reproduce the initial field signal and pattern.",
        )
    spread = max(float(np.max(np.ptp(a, axis=0) / floor)) for a in (c0, oc, c1))
    result["largest_repeat_fraction_of_camera"] = spread
    if spread > cfg["max_repeat_fraction"]:
        return finish("unstable", "Repeated exposures at a fixed detent disagree.")
    # Bound the ocular/camera ratio over every repeat and both camera visits. Independent
    # worst-case black errors are deliberately conservative even for a common-offset error.
    lower = np.maximum(0, oc.min(0) - black - err) / ceiling
    upper = np.maximum(0, oc.max(0) - black + err) / floor
    result["ocular_over_camera_by_phase"] = [
        [float(a), float(b)] for a, b in zip(lower, upper)
    ]
    lo, hi = cfg["ocular_ratio_range"]
    if np.any(lower < lo) or np.any(upper > hi):
        if np.all(lower >= 1 - cfg["max_return_fraction"]):
            return finish(
                "no_camera_attenuation",
                "The camera remained as bright at the ocular detent. Inspect the selector and its coupling.",
            )
        if lo > cfg["near_dark_ratio"] and np.all(upper <= cfg["near_dark_ratio"]):
            return finish(
                "expected_residual_missing",
                "The splitter qualification requires a residual camera image at the ocular detent, but the measured port is near dark.",
            )
        return finish(
            "transmission_outside_band",
            "At least one native phase did not meet the commissioned ocular/camera transmission interval.",
        )
    if lo > cfg["near_dark_ratio"] and not quality[1]["accepted"]:
        return finish(
            "residual_target_unresolved",
            "The ocular detent transmitted light but the residual image did not resolve the target.",
        )
    # A bright localized leak can leave the field median at the dark pedestal.
    # Qualify the upper tail on every Bayer phase against the same registered band.
    high_camera = np.asarray([s["bright_counts"] for s in first + last])
    high_ocular = np.asarray([s["bright_counts"] for s in ocular])
    high_lo = np.maximum(0, high_ocular.min(0) - black - err) / (
        high_camera.max(0) - black + err
    )
    high_hi = np.maximum(0, high_ocular.max(0) - black + err) / (
        high_camera.min(0) - black - err
    )
    result["ocular_over_camera_p99_by_phase"] = [
        [float(a), float(b)] for a, b in zip(high_lo, high_hi)
    ]
    if np.any(high_lo < lo) or np.any(high_hi > hi):
        return finish(
            "nonuniform_transmission",
            "The field median passed, but the bright-tail response in a sensor phase missed the commissioned band.",
        )
    if hi <= cfg["near_dark_ratio"]:
        return finish(
            "camera_port_suppressed",
            "Every ocular-detent camera phase is inside the registered near-dark band, and the camera field returned.",
            True,
        )
    same = min(target_correlation(first[0]["quality"], a["quality"]) for a in ocular)
    result["residual_field_correlation"] = same
    if same < 0.90:
        return finish(
            "residual_target_changed",
            "The residual light did not reproduce the camera target's registered structure.",
        )
    return finish(
        "residual_camera_image",
        "The ocular detent retained a resolved image within the commissioned splitter band and the camera field returned.",
        True,
    )


async def verify_selector(job, key):
    d = job.device
    options = profiles(d.conf.get("beam_path_check"), d.axes)
    marks = d.axes[AXIS]["settings"]
    prefix = digest(job.dir.name + ":" + key)
    async with d.held_homing_leases(include_camera=True):
        await job.guard()
        position = job.state["referenced_settings"].get("beam_path")
        if position not in ("camera", "ocular"):
            raise ValueError("Start from a registered camera or ocular detent.")
        expected = deepcopy(await stage_scope(job, beam_path=position))
        matches = [cfg for cfg in options if matches_field(cfg, expected)]
        if len(matches) != 1:
            raise ValueError(
                "Select a unique qualified selector target, objective and stationary field."
            )
        cfg = matches[0]
        if (cfg["camera_id"], cfg["serial"]) != (
            d.conf["camera_id"],
            d.conf["camera_serial"],
        ):
            raise ValueError(
                "The selector qualification belongs to a different acquisition camera."
            )
        live = job.state["spindles"][AXIS]
        ends = [marks[p] for p in ("camera", "ocular")]
        if (
            not live["lower"] <= min(ends) <= max(ends) <= live["upper"]
            or max(ends) - min(ends) > live["max_move"]
        ):
            raise ValueError(
                "Both selector detents must fit one commissioned move and the spindle window."
            )

        def barrel():
            report = job.state["objective_reader"]
            if report.get("status") != "seated":
                raise RuntimeError("The independent reader lost the seated barrel.")
            return {k: report[k] for k in BARREL_FIELDS}

        identity = barrel()
        receipt = dict(
            qualification_id=cfg["qualification_id"],
            qualification=cfg,
            evidence=expected["evidence"],
            fingerprint=expected["fingerprint"],
            slide=expected["custody"]["stage"],
            barrel=identity,
            initial_detent=position,
            moves=[],
            samples=[],
        )
        signature = stamp = None
        ids = set()
        in_flight = None
        phases = []

        async def check():
            await job.guard()
            if (
                barrel() != identity
                or await stage_scope(job, beam_path=position) != expected
            ):
                raise RuntimeError(
                    "The selector baseline, stationary spindles, barrel or custody changed."
                )

        try:
            for phase, detent in (
                ("camera_initial", "camera"),
                ("ocular_challenge", "ocular"),
                ("camera_return", "camera"),
            ):
                await check()
                if position != detent:
                    prior = expected["spindles"][AXIS]

                    def check_axis(state, _):
                        if compact(state) != prior:
                            raise ValueError(
                                "AX08 changed immediately before the selector move."
                            )

                    in_flight = detent
                    motion = await d.move(
                        AXIS,
                        target=marks[detent],
                        key=f"beam-move-{prefix}-{len(receipt['moves'])}",
                        home_check=check_axis,
                    )
                    receipt["moves"].append(motion)
                    job.event(
                        "move",
                        f"Set the selector to its {detent} detent.",
                        axis=AXIS,
                        operation=motion,
                    )
                    expected["spindles"][AXIS] = dict(
                        prior,
                        absolute_pulses=marks[detent],
                        encoder_edges=motion["result"]["encoder_edges"],
                    )
                    position = detent
                    in_flight = None
                    await check()
                deadline = asyncio.get_running_loop().time() + cfg["settle_ms"] / 1000
                while (wait := deadline - asyncio.get_running_loop().time()) > 0:
                    if job.cancel():
                        await job.guard()
                    d.check_homing_leases()
                    await asyncio.sleep(min(wait, 0.10))
                pair = []
                for repeat in range(2):
                    await check()
                    frame = await job.capture(
                        f"Measure camera-port light at the {detent} detent.",
                        stage_reference=True,
                        selector_probe=detent,
                        key=f"beam-frame-{prefix}-{phase}-{repeat}",
                    )
                    meta = frame["sensor"]
                    current = {k: meta[k] for k in CAMERA_FIELDS}
                    barrier = (
                        meta["barrier_sequence"],
                        meta["barrier_device_timestamp_us"],
                    )
                    now = (meta["sequence"], meta["device_timestamp_us"])
                    op = meta["operation_id"]
                    if (
                        frame["stage_reference"] != expected
                        or barrel() != identity
                        or frame["selector_probe"] != detent
                        or (signature is not None and signature != current)
                        or not op
                        or op in ids
                        or not meta["stream_epoch"]
                        or now == (None, None)
                        or not advanced(stamp, barrier)
                        or not advanced(barrier, now)
                    ):
                        raise RuntimeError(
                            "The selector exposure, camera signature or stationary pose changed."
                        )
                    signature, stamp = current, now
                    ids.add(op)
                    measurement = await asyncio.to_thread(
                        extract, job.dir / frame["raw_frame"], meta, cfg
                    )
                    pair.append(measurement)
                    sample = dict(
                        phase=phase,
                        detent=detent,
                        spindle=expected["spindles"][AXIS],
                        roi=measurement["roi"],
                        medians_counts=measurement["medians_counts"],
                        bright_counts=measurement["bright_counts"],
                        peak_white_clip=measurement["peak_white_clip"],
                        frame=frame["frame"],
                        raw_frame=frame["raw_frame"],
                        frame_id=meta["frame_id"],
                        sha256=meta["sha256"],
                        operation_id=op,
                    )
                    receipt["samples"].append(sample)
                    job.event(
                        "observation",
                        f"Recorded native camera counts at {detent}.",
                        beam_path_sample=sample,
                    )
                phases.append(pair)
            await check()
            report = classify(cfg, phases)
            receipt.update(
                assessment=report,
                status=report["status"],
                final_detent=position,
                camera=signature,
            )
            return receipt
        except BaseException as exc:
            job.event(
                "status",
                "Selector check interrupted. Inspect the settled pose before commanding further motion.",
                beam_path_interruption=dict(
                    detail=str(exc),
                    last_settled_detent=position,
                    moving_toward=in_flight,
                    completed_moves=len(receipt["moves"]),
                    accepted_samples=len(receipt["samples"]),
                ),
            )
            raise
