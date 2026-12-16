"""Learn a local two-knob image displacement map from witnessed native camera frames."""

import math
import time
from pathlib import Path

import numpy as np

from triAct.camera.owner import advanced, CameraError
from triAct.loader.endpoint import SENSOR
from .camera_focus import CAMERA_FIELDS, native_region, timestamp
from .focus_home import compact, custody_state, idle

XY = ("AX03", "AX04")
ROLES = ("origin", "x_probe", "x_return", "y_probe", "y_return", "combined")
MAX_CLOSURE = 1.5  # native pixels
MAX_RESIDUAL = 1.5


def stage_custody(inv):
    active = {name for i, name in enumerate(SENSOR) if inv["sensors"] & (1 << i)}
    required = {
        "chain",
        "rack",
        "index_valid",
        "x_clear",
        "jaw_open",
        "grip_empty",
        "stage_glass",
        "clip_closed",
        "gate_closed",
        "braked",
        "io_healthy",
    }
    forbidden = {
        "motion",
        "condenser_supply",
        "brake_free",
        "x_stage",
        "x_slot",
        "jaw_grip",
        "grip_glass",
        "stage_empty",
        "gate_open",
        "clip_open",
    }
    if (
        inv["uncertain"]
        or inv["action"]
        or not inv["stage"]
        or required - active
        or active & forbidden
    ):
        raise ValueError(
            "Witness a registered slide under the closed clip with the loader parked clear."
        )
    return custody_state(inv)


async def stage_scope(job, *, beam_path="camera", passive_xy=False):
    """Take a stationary read under the stage, optics, loader and camera leases."""
    d = job.device
    d.check_homing_leases()
    states = job.state["spindles"]
    if set(states) != {f"AX{i:02}" for i in range(1, 10)}:
        raise ValueError(
            "Register all nine fitted spindles for a stage reference exposure."
        )
    settings = job.state["referenced_settings"]
    if beam_path not in ("camera", "ocular"):
        raise ValueError("A stationary exposure requires a named selector detent.")
    if settings.get("beam_path") != beam_path or settings.get("objective") not in (
        "4",
        "10",
        "20",
        "40",
    ):
        raise ValueError(
            f"Select a registered dry objective and the {beam_path} beam path."
        )
    for axis, spindle in states.items():
        if passive_xy and axis in XY and spindle.get("clutch_required"):
            if (spindle["clutch_state"] != "engaged" or spindle["motor_permit"]
                    or not 0 <= spindle["vm_mv"] < 1000 or spindle["clutch_epoch"] is None):
                raise ValueError(f"Wait for {axis} to settle with its clutch engaged and motor supply off.")
        else:
            if not spindle["reference_valid"]:
                raise ValueError(f"{axis} requires a fresh motor reference for this stage operation.")
            idle(spindle)
    inv = await d.inventory()
    custody = stage_custody(inv)
    extra = {}
    landmark = d.conf.get("stage_landmark")
    if landmark is not None:
        landmark = validate_stage_landmark(landmark)
        if (
            landmark["slide_id"] == inv["stage"]
            and str(landmark["objective"]) == settings["objective"]
        ):
            extra["landmark"] = landmark
    spindles = {a: compact(s) for a, s in states.items()}
    if passive_xy:
        for axis in XY:
            state = states[axis]
            spindles[axis]["reference_valid"] = state["reference_valid"]
            if not state["reference_valid"]:
                del spindles[axis]["absolute_pulses"]
    return dict(
        **extra,
        spindles=spindles,
        objective=settings["objective"],
        custody=custody,
        evidence="fixture" if d.conf.get("test_fixture") else "instrument",
        fingerprint=await d.fingerprint(),
    )


def _correlation(before, after, exclude=None):
    """Search translations without wrapping. Return the native-grid displacement and competing peak."""
    h, w = before.shape
    dy, dx = h // 5, w // 5
    if min(dx, dy) < 6:
        raise ValueError(
            "The raw ROI is too small to register two-dimensional texture."
        )
    template = before[dy : h - dy, dx : w - dx]
    th, tw = template.shape
    if exclude is not None:
        import cv2

        # Remove the code and its clear margin from the source patch. Including
        # a filled-in rectangle in the pixels would create an artificial matching feature.
        lo = np.floor(exclude.min(axis=0)).astype(int)
        hi = np.ceil(exclude.max(axis=0)).astype(int)
        pad = np.ceil((hi - lo) / 6).astype(int) + 2
        x0, y0 = np.maximum(lo - pad, 0)
        x1, y1 = np.minimum(hi + pad + 1, [w, h])
        mask = np.ones((h, w), np.uint8)
        mask[y0:y1, x0:x1] = 0
        mask = mask[dy : h - dy, dx : w - dx]
        kept = template[mask.astype(bool)]
        if kept.size < max(128, template.size // 4) or kept.std() < 0.018:
            raise ValueError(
                "Insufficient independent specimen texture around the registered field mark."
            )
        scores = cv2.matchTemplate(
            after.astype(np.float32),
            template.astype(np.float32),
            cv2.TM_CCOEFF_NORMED,
            mask=mask,
        )
        scores[~np.isfinite(scores)] = -1
    else:
        centered = template - template.mean()
        energy = np.sum(centered * centered)
        if energy <= 1e-6:
            raise ValueError("The reference image lacks texture in the search region.")
        # The central patch is wholly contained in the target at every searched shift.
        # Only the non-wrapped, valid area of this FFT correlation is considered.
        kernel = np.fft.rfft2(centered, s=(h, w), axes=(0, 1))
        corr = np.fft.irfft2(np.fft.rfft2(after) * kernel.conj(), s=(h, w), axes=(0, 1))

        def sums(values):
            table = np.pad(values.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
            return (
                table[th:, tw:]
                - table[:-th, tw:]
                - table[th:, :-tw]
                + table[:-th, :-tw]
            )

        area = th * tw
        var = np.maximum(sums(after * after) - sums(after) ** 2 / area, 0)
        scores = corr[: h - th + 1, : w - tw + 1] / np.sqrt(
            np.maximum(var * energy, 1e-24)
        )
    y, x = np.unravel_index(np.argmax(scores), scores.shape)
    if min(x, y, 2 * dx - x, 2 * dy - y) < 2:
        raise ValueError("Image displacement reached the registration search boundary.")
    peak = float(scores[y, x])
    outside = scores.copy()
    outside[max(0, y - 2) : y + 3, max(0, x - 2) : x + 3] = -1
    runner = float(outside.max())
    if peak < 0.85 or peak - runner < 0.035:
        raise ValueError(
            "The images lack a unique matching patch (weak or repeated texture)."
        )

    def sub(a, b, c):
        return (
            float(np.clip(0.5 * (a - c) / (a - 2 * b + c), -0.5, 0.5))
            if a - 2 * b + c < -1e-8
            else 0.0
        )

    return (
        np.array(
            [
                x - dx + sub(scores[y, x - 1], peak, scores[y, x + 1]),
                y - dy + sub(scores[y - 1, x], peak, scores[y + 1, x]),
            ]
        ),
        peak,
        runner,
    )


def image_shift(before, after, stride, *, exclude_before=None, exclude_after=None):
    forward, peak, runner = _correlation(before, after, exclude_before)
    reverse, back_peak, back_runner = _correlation(after, before, exclude_after)
    disagreement = float(np.linalg.norm(forward + reverse) * stride)
    if disagreement > 1.0:
        raise ValueError("Forward and reverse native-image matches disagree.")
    return dict(
        shift_xy_px=((forward - reverse) * (stride / 2)).tolist(),
        correlation=min(peak, back_peak),
        peak_margin=min(peak - runner, back_peak - back_runner),
        reverse_error_px=disagreement,
    )


def stage_signature(frame):
    witness = frame["stage_reference"]
    return dict(
        fingerprint=witness["fingerprint"],
        evidence=witness["evidence"],
        objective=witness["objective"],
        camera={k: frame["sensor"][k] for k in CAMERA_FIELDS},
        stationary_spindles={
            k: v for k, v in witness["spindles"].items() if k not in XY
        },
        stage_spindles={
            k: {f: v for f, v in witness["spindles"][k].items() if f in ("uid", "boot", "clutch_epoch")} for k in XY
        },
    )


def _samples(directory, frames):
    positions, edges, regions = [], [], []
    initial = frames[0]
    signature = stage_signature(initial)
    custody = initial["stage_reference"]["custody"]
    last_stamp, last_time = None, -math.inf
    for field in ("frame_id", "operation_id"):
        if len({f["sensor"][field] for f in frames}) != len(frames):
            raise ValueError("Each reference exposure needs a distinct acquisition.")
    for frame in frames:
        m, s = frame["sensor"], frame["stage_reference"]
        if stage_signature(frame) != signature or s["custody"] != custody:
            raise ValueError(
                "Camera configuration, slide custody or stationary optics changed between exposures."
            )
        stamp = (m["sequence"], m["device_timestamp_us"])
        barrier = (m["barrier_sequence"], m["barrier_device_timestamp_us"])
        try:
            fresh = advanced(last_stamp, barrier) and advanced(barrier, stamp)
        except CameraError as exc:
            raise ValueError(
                "Camera identity clocks changed during stage registration."
            ) from exc
        if (
            stamp == (None, None)
            or not fresh
            or not last_time <= timestamp(m["request_utc"]) <= timestamp(m["pull_utc"])
        ):
            raise ValueError(
                "Reference frames must be fresh, chronological camera acquisitions."
            )
        last_stamp, last_time = stamp, timestamp(m["pull_utc"])
        positions.append([s["spindles"][k]["absolute_pulses"] for k in XY])
        edges.append([s["spindles"][k]["encoder_edges"] for k in XY])
        region, _ = native_region(directory / frame["raw_frame"], m)
        regions.append(region)
    stride = 1 if initial["sensor"]["fourcc"] == "YYYY" else 2
    return np.asarray(positions), np.asarray(edges), regions, stride, signature


def validate_stage_landmark(profile):
    """Installer attests this permanent field mark occurs once on this registered slide."""
    fields = {
        "qualification_id",
        "slide_id",
        "objective",
        "marker_id",
        "unique_on_slide",
    }
    if (
        not isinstance(profile, dict)
        or set(profile) != fields
        or any(
            not isinstance(profile[k], str) or not profile[k].strip()
            for k in ("qualification_id", "slide_id")
        )
        or type(profile["objective"]) is not int
        or profile["objective"] not in (4, 10, 20, 40)
        or type(profile["marker_id"]) is not int
        or not 0 <= profile["marker_id"] < 50
        or profile["unique_on_slide"] is not True
    ):
        raise ValueError(
            "Register one slide-unique DICT_4X4_50 specimen field mark at a dry objective."
        )
    return dict(profile)


def _lens(frame):
    witness = frame.get("objective_identity")
    if witness is not None:
        return {k: witness[k] for k in ("registration", "barrel_id")}


def _marker(region, stride, profile):
    import cv2

    params = cv2.aruco.DetectorParameters()
    params.errorCorrectionRate = 0
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    params.cornerRefinementWinSize = 2
    detector = cv2.aruco.ArucoDetector(
        cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50), params
    )
    gray = np.rint(region * 255).astype(np.uint8)
    corners, ids, _ = detector.detectMarkers(gray)
    if ids is None or ids.ravel().tolist() != [profile["marker_id"]]:
        raise ValueError(
            "Missing, duplicate or incorrect commissioned specimen field mark."
        )
    quad = corners[0][0].astype(float)
    lengths = np.linalg.norm(quad - np.roll(quad, 1, axis=0), axis=1)
    if (
        lengths.min() < 18
        or np.any(quad.min(axis=0) < 4)
        or np.any(quad.max(axis=0) > np.array(gray.shape[::-1]) - 5)
    ):
        raise ValueError(
            "The registered field mark is clipped or insufficiently resolved."
        )
    return quad * stride


def _anchor_region(directory, sample, signature):
    root = Path(directory).resolve()
    path = (root / sample["raw_frame"]).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(
            "The original RAW specimen anchor is unavailable in the registration run."
        )
    try:
        return native_region(path, dict(signature["camera"], sha256=sample["sha256"]))[0]
    except (OSError, EOFError) as exc:
        raise ValueError("Cannot read the original RAW specimen anchor.") from exc


def _check_archive(model, frames, *, scope_field="stage_reference"):
    archive = model.get("specimen_anchor")
    if not archive:
        raise ValueError(
            "This calibration lacks a witnessed specimen anchor. Acquire a fresh registration."
        )
    if any(_lens(f) != archive["lens"] for f in frames):
        raise ValueError(
            "The registered physical barrel differs from the specimen anchor."
        )
    if any(f[scope_field].get("landmark") != archive["landmark"] for f in frames):
        raise ValueError("The commissioned specimen landmark profile changed.")
    frame_ids = {s["frame_id"] for s in model["samples"]}
    operations = {s["operation_id"] for s in model["samples"]}
    if any(
        f["sensor"]["frame_id"] in frame_ids
        or f["sensor"]["operation_id"] in operations
        for f in frames
    ):
        raise ValueError(
            "Acquire a new verification pair after the calibration exposures."
        )
    initial = frames[0]["sensor"]
    try:
        ok = advanced(
            archive["last_stamp"],
            (initial["barrier_sequence"], initial["barrier_device_timestamp_us"]),
        )
    except CameraError as exc:
        raise ValueError(
            "Camera identity clocks changed since the original exposure."
        ) from exc
    if not ok:
        raise ValueError(
            "The current camera barrier predates the archived acquisition."
        )
    return archive


def _compare_anchor(directory, model, p, regions, stride, *, require_mark):
    """Select each original by counted position before looking at the current pixels."""
    matrix = np.asarray(model["matrix_px_per_pulse"])
    samples = model["samples"]
    anchor = model.get("specimen_anchor", {})
    cached = {}
    matches = []
    for position, region in zip(p, regions):
        i = min(
            range(len(samples)),
            key=lambda j: np.linalg.norm(
                matrix @ (position - samples[j]["position_pulses"])
            ),
        )
        past = samples[i]
        if i not in cached:
            original = _anchor_region(directory, past, model["signature"])
            corners = (
                _marker(original, stride, anchor["landmark"]) if require_mark else None
            )
            cached[i] = original, corners
        original, corners = cached[i]
        current = _marker(region, stride, anchor["landmark"]) if require_mark else None
        observed = image_shift(
            original,
            region,
            stride,
            exclude_before=corners / stride if require_mark else None,
            exclude_after=current / stride if require_mark else None,
        )
        expected = matrix @ (position - past["position_pulses"])
        shift = np.asarray(observed["shift_xy_px"])
        record = dict(
            original_frame_id=past["frame_id"],
            original_sha256=past["sha256"],
            original_operation_id=past["operation_id"],
            original_raw_frame=past["raw_frame"],
            original_position_pulses=past["position_pulses"],
            uncommanded_xy_px=(shift - expected).tolist(),
            **observed,
        )
        if require_mark:
            error = float(np.linalg.norm(current - corners - shift, axis=1).max())
            if error > MAX_RESIDUAL:
                raise ValueError(
                    "The specimen mark corners and independent field translation disagree."
                )
            record.update(
                corner_error_px=error,
                original_corners_px=corners.tolist(),
                observed_corners_px=current.tolist(),
            )
        matches.append(record)
    return matches


def calibrate_stage(directory, keys, frames):
    p, e, regions, stride, signature = _samples(directory, frames)
    dx, dy = p[1] - p[0], p[3] - p[0]
    both = p[5] - p[0]
    if (
        np.any(p[[2, 4]] != p[0])
        or dx[1]
        or dy[0]
        or min(abs(dx[0]), abs(dy[1])) < 5
        or np.any(both == 0)
        or np.any(abs(both) > abs(np.array([dx[0], dy[1]])))
        or np.any(both * np.array([dx[0], dy[1]]) < 0)
    ):
        raise ValueError(
            "Supply origin, X probe, X return, Y probe, Y return, then an independent XY check inside the sampled rectangle."
        )
    de = e - e[0]
    if (
        np.any(abs(de[[2, 4]]) > 1)
        or abs(de[1, 1]) > 1
        or abs(de[3, 0]) > 1
        or min(abs(de[1, 0]), abs(de[3, 1])) < 1
        or np.any(de[5] * np.array([de[1, 0], de[3, 1]]) <= 0)
    ):
        raise ValueError(
            "Stage encoder evidence disagrees with the probe and return sequence."
        )
    measured = [image_shift(regions[0], r, stride) for r in regions[1:]]
    shifts = np.array([m["shift_xy_px"] for m in measured])
    if max(np.linalg.norm(shifts[[1, 3]], axis=1)) > MAX_CLOSURE:
        raise ValueError(
            "The stage did not return to the starting image within 1.5 native pixels."
        )
    axes = shifts[[0, 2]].T
    lengths = np.linalg.norm(axes, axis=0)
    if np.min(lengths) < 5 or np.linalg.cond(axes / lengths) > 4:
        raise ValueError(
            "The two probes must produce independent, measurable image shifts."
        )
    matrix = axes / np.array([dx[0], dy[1]])
    expected = matrix @ both
    residual = float(np.linalg.norm(shifts[4] - expected))
    if (
        min(np.linalg.norm(matrix[:, j] * both[j]) for j in range(2)) < 2
        or residual > MAX_RESIDUAL
    ):
        raise ValueError(
            "The independent two-axis move did not verify the learned image map."
        )
    scope = frames[0]["stage_reference"]
    landmark = scope.get("landmark")
    lens = _lens(frames[0])
    if any(
        _lens(f) != lens or f["stage_reference"].get("landmark") != landmark
        for f in frames
    ):
        raise ValueError(
            "Physical barrel or specimen landmark profile changed during registration."
        )
    if landmark is not None:
        validate_stage_landmark(landmark)
        if (
            landmark["slide_id"] != scope["custody"]["stage"]
            or str(landmark["objective"]) != scope["objective"]
        ):
            raise ValueError(
                "Landmark is registered for a different slide or objective."
            )
        quads = [_marker(region, stride, landmark) for region in regions]
        if any(
            np.linalg.norm(quad - quads[0] - offset, axis=1).max() > MAX_RESIDUAL
            for quad, offset in zip(quads[1:], shifts)
        ):
            raise ValueError(
                "The field mark did not translate with the calibrated specimen."
            )
    final_sensor = frames[-1]["sensor"]
    return dict(
        specimen_anchor=dict(
            landmark=landmark,
            lens=lens,
            custody=scope["custody"],
            last_stamp=[final_sensor["sequence"], final_sensor["device_timestamp_us"]],
        ),
        schema="triact.stage-registration/1",
        signature=signature,
        slide=frames[0]["stage_reference"]["custody"]["stage"],
        matrix_px_per_pulse=matrix.tolist(),
        axis_order=list(XY),
        image_axes=["columns right", "stored rows down"],
        sampled_bounds_pulses=np.stack((p.min(0), p.max(0)), axis=1).tolist(),
        validation_error_px=residual,
        max_return_error_px=float(max(np.linalg.norm(shifts[[1, 3]], axis=1))),
        samples=[
            dict(
                role=role,
                command_key=k,
                frame=f["frame"],
                raw_frame=f["raw_frame"],
                frame_id=f["sensor"]["frame_id"],
                sha256=f["sensor"]["sha256"],
                operation_id=f["sensor"]["operation_id"],
                pull_utc=f["sensor"]["pull_utc"],
                position_pulses=pos.tolist(),
                encoder_edges=edge.tolist(),
                **match,
            )
            for role, k, f, pos, edge, match in zip(
                ROLES, keys, frames, p, e, [{}, *measured]
            )
        ],
    )


def plan_shift(directory, model, frames, requested, *, registration_directory=None):
    """Validate remembered calibration using an independent local pair before inverting it."""
    p, e, regions, stride, sig = _samples(directory, frames)
    if (
        sig != model["signature"]
        or frames[0]["stage_reference"]["custody"]["stage"] != model["slide"]
    ):
        raise ValueError(
            "The remembered registration belongs to different optics, spindle settings or slide."
        )
    matrix = np.array(model["matrix_px_per_pulse"])
    bounds = np.array(model["sampled_bounds_pulses"])
    delta = p[1] - p[0]
    if (
        np.any(delta == 0)
        or np.any((e[1] - e[0]) == 0)
        or min(np.linalg.norm(matrix[:, j] * delta[j]) for j in range(2)) < 2
    ):
        raise ValueError(
            "Verify both knobs with two fresh exposures and a measurable two-axis move."
        )
    if any(
        f["sensor"]["frame_id"] in {s["frame_id"] for s in model["samples"]}
        for f in frames
    ):
        raise ValueError(
            "Acquire a new verification pair after the calibration exposures."
        )
    if not (
        timestamp(model["samples"][-1]["pull_utc"])
        < timestamp(frames[0]["sensor"]["request_utc"])
        and 0 <= time.time() - timestamp(frames[-1]["sensor"]["pull_utc"]) <= 120
    ):
        raise ValueError("Recheck the learned mapping with a current exposure pair.")
    match = image_shift(*regions, stride)
    residual = float(np.linalg.norm(matrix @ delta - match["shift_xy_px"]))
    if residual > MAX_RESIDUAL:
        raise ValueError(
            "The fresh image shift disagrees with the remembered stage registration."
        )
    archive = _check_archive(model, frames) if model.get("specimen_anchor") else {}
    anchors = _compare_anchor(
        registration_directory or directory,
        model,
        p,
        regions,
        stride,
        require_mark=archive.get("landmark") is not None,
    )
    if any(np.linalg.norm(a["uncommanded_xy_px"]) > MAX_RESIDUAL for a in anchors):
        raise ValueError(
            "The specimen field moved relative to the archived spindle coordinates. "
            "Recover a registered landmark or acquire a new calibration."
        )
    proof = {"specimen_anchor_checks": anchors}
    return dict(
        **_plan(p[1], matrix, bounds, requested, checked=p),
        verification=match,
        verification_error_px=residual,
        **proof,
    )


def _plan(start, matrix, bounds, requested, *, checked):
    requested = np.asarray(requested, dtype=float)
    if requested.shape != (2,) or not np.all(np.isfinite(requested)):
        raise ValueError("Supply a finite two-dimensional image shift.")
    desired = np.linalg.solve(matrix, requested)
    rounded_target = start + np.rint(desired)
    if not np.all(np.isfinite(rounded_target)) or any(
        np.any((v < bounds[:, 0]) | (v > bounds[:, 1]))
        for v in (*checked, rounded_target)
    ):
        raise ValueError(
            "The requested image shift exceeds the observed stage rectangle."
        )
    # Search integer pulse pairs within the declared pixel tolerance. The
    # bounded rectangle and camera-error ellipse include every acceptable pair.
    inverse = np.linalg.inv(matrix)
    rounded_error = np.linalg.norm(matrix @ np.rint(desired) - requested)
    radius = (min(MAX_RESIDUAL, rounded_error) + 1e-8) * np.linalg.norm(inverse, axis=1)
    lower = np.maximum(np.ceil(desired - radius).astype(int), bounds[:, 0] - start)
    upper = np.minimum(np.floor(desired + radius).astype(int), bounds[:, 1] - start)
    # Enumerate the narrower interval. With two independent columns its size
    # stays bounded even if one spindle has much finer resolution.
    fixed = int(np.argmin(radius))
    other = 1 - fixed
    column = matrix[:, other]
    options = []
    for count in range(int(lower[fixed]), int(upper[fixed]) + 1):
        if lower[other] > upper[other]:
            break
        remaining = requested - matrix[:, fixed] * count
        pair = np.zeros(2, dtype=int)
        pair[fixed] = count
        pair[other] = np.clip(
            np.rint(column @ remaining / (column @ column)), lower[other], upper[other]
        )
        options.append(
            (
                float(np.linalg.norm(matrix @ pair - requested)),
                int(np.abs(pair).sum()),
                *pair,
            )
        )
    if not options or min(options)[0] > MAX_RESIDUAL:
        raise ValueError(
            "The stage pulse resolution cannot achieve the requested pixel tolerance."
        )
    estimate, _, x, y = min(options)
    offset = np.array([x, y])
    final = start + offset
    return dict(
        start_pulses=start.tolist(),
        target_pulses=final.astype(int).tolist(),
        relative_pulses=offset.astype(int).tolist(),
        requested_shift_xy_px=requested.tolist(),
        predicted_shift_xy_px=(matrix @ offset).tolist(),
        quantization_error_px=estimate,
    )


def _registered_location(registration_directory, model, frames, observations):
    p, edges, regions, stride, sig = observations
    archive = _check_archive(model, frames)
    profile = archive["landmark"]
    if profile is None:
        raise ValueError(
            "Manual-use recovery requires a commissioned slide-unique specimen field mark."
        )
    validate_stage_landmark(profile)
    custody = frames[0]["stage_reference"]["custody"]
    if (
        sig != model["signature"]
        or custody != archive["custody"]
        or custody["stage"] != model["slide"]
    ):
        raise ValueError(
            "Optics, stage identity or continuous slide custody changed since registration."
        )
    if not (
        timestamp(model["samples"][-1]["pull_utc"])
        < timestamp(frames[0]["sensor"]["request_utc"])
        and 0 <= time.time() - timestamp(frames[-1]["sensor"]["pull_utc"]) <= 120
    ):
        raise ValueError(
            "Acquire a fresh set of recovery photographs after the calibration."
        )
    matrix = np.asarray(model["matrix_px_per_pulse"])
    bounds = np.asarray(model["sampled_bounds_pulses"])
    if np.any(p < bounds[:, 0]) or np.any(p > bounds[:, 1]):
        raise ValueError(
            "Recovery probes must stay inside the original counted stage rectangle."
        )
    matches = _compare_anchor(
        registration_directory, model, p, regions, stride, require_mark=True
    )
    offsets = np.asarray([m["uncommanded_xy_px"] for m in matches])
    offset = np.median(offsets, axis=0)
    spread = float(np.max(np.linalg.norm(offsets - offset, axis=1)))
    if spread > MAX_RESIDUAL:
        raise ValueError("The specimen moved relative to the stage during recovery.")
    inverse = np.linalg.inv(matrix)
    translation = inverse @ offset
    # This is a deterministic screening allowance, not a metrology confidence interval.
    pixel_guard = (
        MAX_RESIDUAL
        + spread
        + model["validation_error_px"]
        + model["max_return_error_px"]
    )
    pulse_guard = pixel_guard * np.linalg.norm(inverse, axis=1)
    guarded = np.column_stack(
        (
            np.maximum(bounds[:, 0], np.ceil(bounds[:, 0] - translation + pulse_guard)),
            np.minimum(
                bounds[:, 1], np.floor(bounds[:, 1] - translation - pulse_guard)
            ),
        )
    ).astype(int)
    if np.any(p < guarded[:, 0]) or np.any(p > guarded[:, 1]):
        raise ValueError(
            "The specimen or a probe lies outside the guarded stage rectangle."
        )
    return dict(
        schema="triact.stage-location/1",
        landmark=profile,
        lens=archive["lens"],
        evidence=sig["evidence"],
        custody=custody,
        original_bounds_pulses=bounds.tolist(),
        qualified_bounds_pulses=guarded.tolist(),
        field_offset_xy_px=offset.tolist(),
        effective_minus_counted_pulses=translation.tolist(),
        screening_guard_px=pixel_guard,
        screening_guard_pulses=pulse_guard.tolist(),
        max_offset_disagreement_px=spread,
        samples=[
            dict(
                role=role,
                frame_id=f["sensor"]["frame_id"],
                operation_id=f["sensor"]["operation_id"],
                sha256=f["sensor"]["sha256"],
                raw_frame=f["raw_frame"],
                frame=f["frame"],
                position_pulses=pos.tolist(),
                encoder_edges=edge.tolist(),
                **match,
            )
            for role, f, pos, edge, match in zip(
                ROLES[: len(frames)], frames, p, edges, matches
            )
        ],
    )


def locate_stage_landmark(directory, registration_directory, model, frame):
    """Locate the coded specimen at rest before any exploratory move. Does not validate the drives."""
    return _registered_location(
        registration_directory, model, [frame], _samples(directory, [frame])
    )


def recover_stage_shift(directory, registration_directory, model, frames, requested):
    """Plan one relative correction after independently relocating the specimen. Never move/re-zero a pod."""
    if len(frames) != 5:
        raise ValueError("Capture rest, X probe, X return, Y probe and Y return.")
    observations = _samples(directory, frames)
    p, edges, regions, stride, _ = observations
    location = _registered_location(registration_directory, model, frames, observations)
    matrix = np.asarray(model["matrix_px_per_pulse"])
    if np.any(p[[2, 4]] != p[0]) or np.any(abs(edges[[2, 4]] - edges[0]) > 1):
        raise ValueError(
            "Both stages must return to their starting counts and encoder position."
        )
    trials = []
    for index, axis in ((1, 0), (3, 1)):
        delta = p[index] - p[0]
        de = edges[index] - edges[0]
        old = model["samples"]
        old_step = old[index]["position_pulses"][axis] - old[0]["position_pulses"][axis]
        old_edges = old[index]["encoder_edges"][axis] - old[0]["encoder_edges"][axis]
        predicted_edges = delta[axis] * old_edges / old_step
        expected = matrix @ delta
        if (
            delta[1 - axis]
            or abs(delta[axis]) < 5
            or np.linalg.norm(expected) < 3
            or abs(de[1 - axis]) > 1
            or de[axis] * predicted_edges <= 0
            or abs(de[axis] - predicted_edges) > 1 + abs(delta[axis] / old_step)
        ):
            raise ValueError(
                "Use independent single-axis probes with measurable signed encoder travel."
            )
        movement = image_shift(regions[0], regions[index], stride)
        closure = image_shift(regions[0], regions[index + 1], stride)
        error = float(np.linalg.norm(expected - movement["shift_xy_px"]))
        if error > MAX_RESIDUAL or np.linalg.norm(closure["shift_xy_px"]) > MAX_CLOSURE:
            raise ValueError(
                "A single-axis response or reversal no longer matches the calibrated map."
            )
        trials.append(
            dict(
                axis=XY[axis],
                delta_pulses=int(delta[axis]),
                delta_edges=int(de[axis]),
                response=movement,
                response_error_px=error,
                closure=closure,
            )
        )

    plan = _plan(
        p[-1],
        matrix,
        np.asarray(location["qualified_bounds_pulses"]),
        requested,
        checked=p,
    )
    plan["specimen_recovery"] = dict(
        location, schema="triact.stage-recovery/1", probes=trials
    )
    return plan


def verify_shift(directory, plan, frames):
    p, _, regions, stride, _ = _samples(directory, frames)
    if p.tolist() != [plan["start_pulses"], plan["target_pulses"]]:
        raise ValueError("The exposures do not bracket the planned spindle positions.")
    recovery = plan.get("specimen_recovery")
    if recovery:
        initial = recovery["samples"][-1]
        if any(
            frames[0]["sensor"][k] != initial[k]
            for k in ("frame_id", "operation_id", "sha256")
        ) or any(
            f["stage_reference"]["custody"] != recovery["custody"]
            or f["stage_reference"].get("landmark") != recovery["landmark"]
            or _lens(f) != recovery["lens"]
            for f in frames
        ):
            raise ValueError(
                "The verification lost the recovered specimen landmark or custody."
            )
    if recovery:
        quads = [_marker(region, stride, recovery["landmark"]) for region in regions]
        match = image_shift(
            *regions,
            stride,
            exclude_before=quads[0] / stride,
            exclude_after=quads[1] / stride,
        )
        if (
            np.linalg.norm(quads[1] - quads[0] - match["shift_xy_px"], axis=1).max()
            > MAX_RESIDUAL
        ):
            raise ValueError("Landed specimen mark and field translation disagree.")
        match["landmark_id"] = recovery["landmark"]["marker_id"]
    else:
        match = image_shift(*regions, stride)
    error = float(
        np.linalg.norm(np.array(match["shift_xy_px"]) - plan["requested_shift_xy_px"])
    )
    return dict(
        status="verified" if error <= MAX_RESIDUAL else "outside tolerance",
        requested_shift_xy_px=plan["requested_shift_xy_px"],
        **match,
        error_px=error,
        tolerance_px=MAX_RESIDUAL,
        source=[
            dict(
                frame_id=f["sensor"]["frame_id"],
                sha256=f["sensor"]["sha256"],
                operation_id=f["sensor"]["operation_id"],
                raw_frame=f["raw_frame"],
            )
            for f in frames
        ],
    )
