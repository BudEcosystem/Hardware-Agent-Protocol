"""Compare detector registration with independent, signed image-plane displacement measurements."""

import argparse
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path

import numpy as np

from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_parked_native import rms
from joint_mount_chd_subpixel_park import box, cells, identify


def shutters(root, entries):
    if len(entries) != 3:
        raise ValueError("each measurement needs three stationary shutters")
    names = [s["file"] for s in entries]
    if len(set(names)) != 3:
        raise ValueError("three different shutter files required")
    results = []
    for item in entries:
        raw = (root / item["file"]).read_bytes()
        if sha256(raw).hexdigest() != item["sha256"]:
            raise ValueError("shutter digest mismatch")
        results.append(decoded(raw))
    return results


def disposition(distance, uncertainty, tolerance):
    if (
        not all(np.isfinite([distance, uncertainty, tolerance]))
        or min(distance, uncertainty) < 0
        or tolerance <= 0
    ):
        raise ValueError("invalid image-plane measurement interval")
    if distance + uncertainty <= tolerance:
        return "within tolerance"
    if distance - uncertainty > tolerance:
        return "outside tolerance"
    return "inconclusive"


def reduce_sheet(filename):
    raw = filename.read_bytes()
    data = json.loads(raw)
    pitch = np.asarray(data["pixel_pitch_xy_um"], dtype=float)
    if pitch.shape != (2,) or not np.isfinite(pitch).all() or np.min(pitch) <= 0:
        raise ValueError("two positive, finite pixel pitches required")
    if (
        data["kind"] not in ("synthetic", "physical")
        or not data["instrument"]
        or not data["independent_reference"]
    ):
        raise ValueError("identify the instrument and the independent reference")
    method = data.get("method", "single phase")
    if method not in ("single phase", "measured phases"):
        raise ValueError("unknown calibration method")
    from joint_mount_chd_dither_library import (
        PHASES,
        DitherLibrary,
        identify as empirical_fit,
    )

    calibration_bounds = {}
    refs = {}
    used = set()

    def fresh(entries):
        hashes = {e["sha256"] for e in entries}
        if len(hashes) != 3 or not used.isdisjoint(hashes):
            raise ValueError("shutter evidence reused")
        used.update(hashes)
        return shutters(filename.parent, entries)

    for label, entries in data["gallery"].items():
        if method == "measured phases":
            phases = {}
            bound = 0.0
            for entry in entries:
                code = tuple(entry["quarter_pixel_index_xy"])
                if code not in PHASES or code in phases:
                    raise ValueError("invalid or repeated calibration phase")
                measured = np.asarray(entry["image_plane_displacement_xy_um"], float)
                uncertainty = float(entry["displacement_radial_bound_um"]) / min(pitch)
                if measured.shape != (2,) or not np.isfinite(measured).all():
                    raise ValueError("invalid calibration reading")
                err = float(np.linalg.norm(measured / pitch - np.array(code) / 4))
                if disposition(err, uncertainty, 0.025) != "within tolerance":
                    raise ValueError(
                        "calibration reading does not locate its quarter-pixel phase"
                    )
                bound = max(bound, err + uncertainty)
                phases[code] = fresh(entry["exposures"])
            refs[label] = DitherLibrary(phases)
            calibration_bounds[label] = bound
            continue
        a = fresh(entries)
        noise = float(np.median([rms(box(x - y)) for x, y in combinations(a, 2)]))
        if not 0.1 <= noise <= 1:
            raise ValueError("reference shutters exceed calibrated noise range")
        refs[label] = (list(cells(np.median(a, axis=0))), noise)
    if len(refs) < 2 or not data["trials"]:
        raise ValueError("two enrolled fields and a trial required")
    results = []
    for row in data["trials"]:
        measured = np.asarray(row["image_plane_displacement_xy_um"], dtype=float)
        if measured.shape != (2,) or not np.isfinite(measured).all():
            raise ValueError("invalid two-axis displacement reading")
        # Includes both independent position readings, signed axis registration,
        # scale, drift and Abbe contributions. Supplied as a radial error bound.
        uncertainty = float(row["displacement_radial_bound_um"]) / min(pitch)
        limit = float(data["tolerance_px"])
        disposition(0, uncertainty, limit)
        requested = row["requested"]
        if requested not in refs:
            raise ValueError("requested field missing from gallery")
        images = fresh(row["exposures"])
        if method == "measured phases":
            fits = [empirical_fit(im, refs, requested) for im in images]
            uncertainty += calibration_bounds[requested]
        else:
            fits = [identify(im, refs, requested) for im in images]
        shifts = np.array([f["shift"] for f in fits])
        estimate = np.median(shifts, axis=0)
        spread = float(np.max(np.linalg.norm(shifts - estimate, axis=1)))
        released = all(f["matches"] for f in fits) and spread <= 0.08
        delta = estimate - measured / pitch
        error = float(np.linalg.norm(delta))
        status = disposition(error, uncertainty, limit) if released else "field held"
        results.append(
            dict(
                id=row["id"],
                requested=requested,
                status=status,
                released=bool(released),
                estimated_shift_px=estimate.tolist(),
                gauge_shift_px=(measured / pitch).tolist(),
                registration_error_px=error if released else None,
                reference_radial_bound_px=uncertainty,
                shutter_spread_px=spread,
                shutter_labels=[f.get("best", f.get("label")) for f in fits],
            )
        )
    if len(set(v["id"] for v in results)) != len(results):
        raise ValueError("duplicate measurement ID")
    return dict(
        kind=data["kind"],
        method=method,
        instrument=data["instrument"],
        independent_reference=data["independent_reference"],
        worksheet_sha256=sha256(raw).hexdigest(),
        tolerance_px=data["tolerance_px"],
        trials=results,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("worksheet", type=Path)
    cli.add_argument("result", type=Path)
    args = cli.parse_args()
    result = reduce_sheet(args.worksheet)
    args.result.write_text(json.dumps(result, indent=2) + "\n")
