"""Integrate synchronized source, drive and shunt measurements at a common DC-link plane."""

import argparse
import csv
import gzip
import json
from pathlib import Path

import numpy as np


def columns(axis_count):
    if type(axis_count) is not int or axis_count < 1:
        raise ValueError("A capture needs at least one drive")
    return (
        "time_s",
        "link_v",
        "source_a",
        *(f"j{i}_a" for i in range(1, axis_count + 1)),
        "shunt_a",
    )


COLUMNS = columns(4)


def analyze(rows, capacitance_f, *, axis_count=4):
    x = np.asarray(rows, dtype=float)
    if (
        x.ndim != 2
        or x.shape[1] != len(columns(axis_count))
        or len(x) < 2
        or not np.isfinite(x).all()
    ):
        raise ValueError(
            "finite synchronized source, drive, shunt and link voltage channels required"
        )
    t, v, feed, *branches, shunt = x.T
    dt = np.diff(t)
    if (
        not np.all(dt > 0)
        or not np.all(v > 0)
        or not np.isfinite(capacitance_f)
        or capacitance_f <= 0
    ):
        raise ValueError(
            "time must advance, with positive voltage and effective capacitance"
        )
    source = v * feed
    drive = np.asarray(branches) * v
    dump = v * shunt

    def integrate(p):
        return np.cumsum((p[1:] + p[:-1]) * 0.5 * dt)

    delta = 0.5 * capacitance_f * (v * v - v[0] * v[0])
    mismatch = integrate(source - drive.sum(axis=0) - dump) - delta[1:]
    result = dict(
        rows=len(x),
        duration_s=float(t[-1] - t[0]),
        maximum_interval_s=float(dt.max()),
        peak_link_v=float(v.max()),
        minimum_link_v=float(v.min()),
        source_delivered_j=float(integrate(source)[-1]),
        drive_signed_input_j=[float(integrate(p)[-1]) for p in drive],
        shunt_j=float(integrate(dump)[-1]),
        shunt_peak_w=float(dump.max()),
        peak_reverse_drive_current_a=np.maximum(0, -np.min(branches, axis=1)).tolist(),
        peak_common_return_w=max(0.0, -float(drive.sum(axis=0).min())),
        final_stored_change_j=float(delta[-1]),
        peak_added_storage_j=float(delta.max()),
        max_prefix_balance_error_j=float(abs(mismatch).max()),
        final_balance_error_j=float(mismatch[-1]),
    )

    if not all(np.isfinite(value).all() for value in result.values()):
        raise ValueError("nonfinite integrated measurement")
    return result


def require_coverage(stats, duration_s, max_gap_s):
    if (
        not all(np.isfinite(v) and v > 0 for v in (duration_s, max_gap_s))
        or duration_s <= max_gap_s
    ):
        raise ValueError("event duration must exceed its positive maximum sample gap")
    if (
        stats["maximum_interval_s"] > max_gap_s + 1e-9
        or abs(stats["duration_s"] - duration_s) > max_gap_s + 1e-9
    ):
        raise ValueError(
            "capture interval or event coverage differs from the acquisition plan"
        )


def load(path, *, axis_count=4):
    header = columns(axis_count)
    openfile = gzip.open if path.suffix == ".gz" else open
    with openfile(path, "rt", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != list(header):
            raise ValueError("use the documented channel names, signs and order")
        values = []
        for row in reader:
            if None in row or None in row.values():
                raise ValueError("incomplete capture row")
            values.append([float(row[k]) for k in header])
    return values


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--axes", type=int, default=4)
    parser.add_argument("--effective-capacitance-f", type=float, required=True)
    parser.add_argument("--expected-duration-s", type=float)
    parser.add_argument("--max-gap-s", type=float)
    args = parser.parse_args()
    stats = analyze(
        load(args.capture, axis_count=args.axes),
        args.effective_capacitance_f,
        axis_count=args.axes,
    )
    if args.expected_duration_s is not None or args.max_gap_s is not None:
        if args.expected_duration_s is None or args.max_gap_s is None:
            parser.error("supply both expected duration and maximum gap")
        require_coverage(stats, args.expected_duration_s, args.max_gap_s)
    print(json.dumps(stats, indent=2, allow_nan=False))
