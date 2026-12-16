"""Blind-to-truth displacement monitoring on three additional recorded microscope fields."""

import csv
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

import numpy as np

from bead_volume import BeadCamera, SCALE
from joint_mount_chd_field_motion import register, combined_state
from joint_mount_chd_field_motion_benchmark import OUT


def run():
    protocol = json.loads((OUT / "holdout-protocol.json").read_bytes())
    method = Path(__file__).with_name("joint_mount_chd_field_motion.py")
    if sha256(method.read_bytes()).hexdigest() != protocol["method_sha256"]:
        raise ValueError("optical decision changed since holdout enrollment")
    conditions = [
        ("none", 0),
        *product(protocol["active_axes"], protocol["image_shift_pixels"]),
    ]
    rows = []
    for field in protocol["fields"]:
        camera = BeadCamera(field=field)
        for base, slew, knob, seed, (axis, shift) in product(
            protocol["base_focus_deg"],
            protocol["travel_deg"],
            protocol["knobs"],
            protocol["noise_seeds"],
            conditions,
        ):
            rng = np.random.default_rng(seed)
            samples = []
            for shutter in range(1, protocol["frames"] + 1):
                d = dict.fromkeys(protocol["knobs"], 0.0)
                d["focus"] = float(base)
                d[knob] += slew * (shutter - 1) / (protocol["frames"] - 1)
                if axis != "none" and shutter in protocol["changed_shutters"]:
                    d[axis] -= shift / SCALE[protocol["active_axes"].index(axis)]
                samples.append(camera.expose(d, rng))
            # Detector receives only raw pixels and the selected knob name.
            pairs = []
            for i, frame in enumerate(samples[1:]):
                pairs.extend(
                    [
                        register(samples[0], frame, knob)["state"],
                        register(samples[i], frame, knob)["state"],
                    ]
                )
            rows.append(
                dict(
                    field=field,
                    source_sha256=camera.spec.sha,
                    focus_deg=base,
                    travel_deg=slew,
                    knob=knob,
                    noise_seed=seed,
                    intervention_axis=axis,
                    shift_px=shift,
                    expected_hold=axis not in ("none", knob),
                    decision=combined_state(pairs),
                )
            )
    with (OUT / "holdout-results.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    run()
