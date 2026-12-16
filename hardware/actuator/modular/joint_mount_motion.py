"""Recover 2 ms controller states from the five commissioned microscope episodes."""

import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
from kit import Layout, ROOT
from twin import Twin, DT

BUILD = ROOT / "generated/post-mount"
RUNS = {
    "first": ("ring-validation", "ring-holdout", "bead"),
    "second": ("ring-holdout", "bead"),
}


def episode(label, case):
    root = BUILD / (
        "commissioning" if label == "first" else "depth-check/commissioning"
    )
    return root / case / "result.json"


def recover(out, label, case):
    src = episode(label, case)
    r = json.loads(src.read_bytes())
    layout = Layout.read(BUILD / "layout.json")
    if not r["passed"] or r["assembly"] != layout.identity:
        raise ValueError("invalid source episode")

    class Recorder(Twin):
        def screen(self, d, static):
            super().screen(d, static)
            samples.append(np.concatenate((d.qpos, d.qvel, d.qacc, d.ctrl)))

    twin = Recorder(layout)
    start = np.zeros(layout.axes)
    states = []
    offsets = [0]
    max_err = 0.0
    count = 0
    bursts = iter(r["motion_bursts"])
    for cmd in r["arm_moves"]:
        if not cmd["lease"] or cmd["state"] != "completed":
            raise ValueError("motion receipt missing")
        samples = []
        end = twin.move(start, cmd["target"], sensor_tracking=True)
        data = np.array(samples)
        start = np.degrees(end.qpos)
        if cmd["phase"].startswith("turn "):
            knob = cmd["phase"].split()[1]
            burst = next(bursts)
            if burst["knob"] != knob:
                raise ValueError("microscope sequence does not match arm")
            for obs in burst["observations"]:
                error = abs(
                    np.degrees(data[obs["wrist_sample"], layout.axes - 1])
                    - obs["wrist_deg"]
                )
                max_err = max(max_err, error)
                count += 1
        states.append(data)
        offsets.append(offsets[-1] + len(data))
    if (
        offsets[-1] + 1 != r["screened_states"]
        or next(bursts, None) is not None
        or max_err > 1e-7
        or count == 0
    ):
        raise ValueError(f"independent wrist readback mismatch: {max_err}")
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out / (label + "-" + case + ".npz"),
        states=np.concatenate(states),
        offsets=offsets,
        source=hashlib.sha256(src.read_bytes()).hexdigest(),
        max_wrist_error_deg=max_err,
        observations=count,
        dt=DT,
    )
    print(label, case, offsets[-1], r["screened_states"], max_err, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("label", choices=RUNS)
    p.add_argument("case")
    a = p.parse_args()
    recover(a.out, a.label, a.case)
