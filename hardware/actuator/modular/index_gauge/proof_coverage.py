"""Search common shaft-clock offsets for an optical alias after an electrical fault."""

from itertools import product
import json
from pathlib import Path

import numpy as np

from index_gauge.beam_sweep import hit_counts
from index_gauge.line_monitor import Channel, decode
from index_gauge.proof_cycle import OFFSET_DEG

HERE = Path(__file__).resolve().parent
STEP = 0.05


def can_report(hits, mapping, expected):
    # On a partly obscured footprint allow either digital amplifier output.
    return ((hits < 9) & (mapping[0] == expected)) | (
        (hits > 0) & (mapping[1] == expected)
    )


def axis_error(mask):
    return np.logical_or.reduce([np.roll(mask, i) for i in (-2, -1, 0, 1, 2)])


def coverage():
    signatures = {}
    for ohms in range(0, 20001, 10):
        ch = Channel(cable_ohms=ohms)
        maps = tuple(decode(ch.sample(s)) for s in ("light", "dark"))
        signatures.setdefault(maps, []).append(ohms)
    angles = np.arange(-3600, 3600) * STEP
    shift = round(OFFSET_DEG / STEP)
    groups = {}
    for mapping, swaps in product(signatures, (False, True)):
        groups[mapping, swaps] = {
            m: np.zeros(len(angles), bool)
            for m in ("point", "single_A", "single_B", "paired")
        }
    # This models the challenged station alone. The simultaneous clear-state
    # check at the other station can only remove candidates from this upper bound.
    normal = ("light", "dark")
    for _, _, _, web, hole in hit_counts(
        HERE / "cad/flag-mesh.npz", 164, angles, (0.2, 0.3, 0.4, 0.5, 0.6)
    ):
        for (mapping, swap), modes in groups.items():
            w, h = ("light", "dark") if swap else ("dark", "light")
            idx = axis_error(can_report(web, mapping, w) & can_report(hole, normal, h))
            post = axis_error(can_report(web, mapping, h) & can_report(hole, normal, w))
            left, right = np.roll(post, shift), np.roll(post, -shift)
            modes["point"] |= idx
            modes["single_A"] |= idx & right
            modes["single_B"] |= idx & left
            modes["paired"] |= idx & left & right
    cases = []
    for (mapping, swap), masks in groups.items():

        def spans(mask):
            indices = np.flatnonzero(mask)
            return [
                [round(angles[g[0]], 2), round(angles[g[-1]], 2)]
                for g in np.split(indices, np.where(np.diff(indices) > 1)[0] + 1)
                if len(g)
            ]

        ohms = signatures[mapping]
        cases.append(
            dict(
                light_reads=mapping[0],
                dark_reads=mapping[1],
                swapped=swap,
                resistance_ranges_ohms=[
                    [int(g[0]), int(g[-1])]
                    for g in np.split(ohms, np.where(np.diff(ohms) > 10)[0] + 1)
                ],
                possible_offsets_deg={m: spans(mask) for m, mask in masks.items()},
            )
        )
    return dict(
        angle_samples=len(angles),
        angle_step_deg=STEP,
        servo_allowance_deg=0.1,
        optical_setups=45,
        resistance_samples=2001,
        resistance_step_ohms=10,
        healthy_setup_signature=["light", "dark"],
        cases=cases,
    )


if __name__ == "__main__":
    report = coverage()
    (HERE / "results/proof-coverage.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    for row in report["cases"]:
        print(
            row["light_reads"],
            row["dark_reads"],
            row["swapped"],
            row["possible_offsets_deg"]["paired"],
        )
