"""Screen the registered reader estimator across the fixture drawing's fit grid."""

import csv
from itertools import product
from pathlib import Path
import numpy as np
from workcell.microscope_acceptance.acceptance import sources, save

sources()
from chd_reader_target_native import TargetFixture
from triAct.rotor_reader.reader import LSB

OUT = (
    Path(__file__).resolve().parent
    / "generated/post-mount/reader-target-fixture/native-reader"
)


def estimate(fixture, cal, ref, state):
    raw = np.rint(fixture.transducers(ref, state) / LSB).astype(int) % 4096
    centers = []
    own = []
    for i, die in enumerate(("bottom", "top")):
        r = raw[i] * LSB
        lut = getattr(cal, die + "_correction_deg")
        knots = np.arange(len(lut)) * 360 / len(lut)
        c = fixture.signs[i] * (
            r + np.interp(r, knots, lut, period=360) - fixture.zeros[i]
        )
        centers.append((c + 180) % 360 - 180)
        own.append(getattr(cal, die + "_error_deg") + cal.quantization(die))
    assert np.max(np.abs(np.diff(centers, axis=0))) <= sum(own)
    bounds = np.array(own)[:, None] + cal.shared_error_deg
    lo = np.min(centers - bounds, axis=0)
    hi = np.max(centers + bounds, axis=0)
    assert np.all((lo <= ref) & (ref <= hi))
    return (lo + hi) / 2


def run(clearance=0.030, name="registered-fit-grid"):
    OUT.mkdir(parents=True, exist_ok=True)
    ref = np.arange(-65, 65.01, 0.25)
    rows = []
    maximum = -1
    witness = None
    for size, sx, sy, az, bx, by in product(
        (3.075, 3.175, 3.275),
        (-0.12, 0.12),
        (-0.12, 0.12),
        range(0, 360, 45),
        (-0.015, 0.015),
        (-0.015, 0.015),
    ):
        g = dict(
            cube_size_mm=size,
            fixed_xy_mm=[sx, sy],
            journal_direction_deg=az,
            board_half_shift_xy_mm=[bx, by],
        )
        g["max_diametral_clearance_mm"] = clearance
        f = TargetFixture(g)
        cal = f.options("light", "AX06")["profile"]
        a, b = (estimate(f, cal, ref, state) for state in (-1, 1))
        diff = np.abs(b - a)
        idx = int(np.argmax(diff))
        if diff[idx] > maximum:
            maximum = float(diff[idx])
            witness = dict(g, external_deg=float(ref[idx]))
        rows.append(
            [size, sx, sy, az, bx, by, ref[idx], diff[idx], np.sum(diff >= 0.6)]
        )
    with (OUT / (name + ".csv")).open("w") as stream:
        w = csv.writer(stream)
        w.writerow(
            [
                "cube mm",
                "static X mm",
                "static Y mm",
                "journal direction deg",
                "board X half shift mm",
                "board Y half shift mm",
                "limiting angle deg",
                "maximum registered shift deg",
                "angle pairs at or above 0.6 deg",
            ]
        )
        w.writerows(rows)
    summary = dict(
        configurations=len(rows),
        external_angles=len(ref),
        angle_pairs=len(rows) * len(ref),
        cases_at_or_above_park_window=sum(bool(r[-1]) for r in rows),
        angle_pairs_at_or_above_park_window=int(sum(r[-1] for r in rows)),
        maximum_registered_shift_deg=maximum,
        witness=witness,
    )
    save(OUT / (name + ".json"), summary)
    print(summary, flush=True)


if __name__ == "__main__":
    run()
    run(0.020, "matched-journal-grid")
