"""Observe the simulated input and output of a seated shaft at each mechanical step."""

from contextlib import contextmanager
from dataclasses import asdict
import math

import numpy as np
from shaft_drive import DT, Parameters, Shaft


STATE = ("input", "rotor", "dial", "rotor_speed", "dial_speed")


@contextmanager
def observe(shaft):
    initial = {name: getattr(shaft, name) for name in STATE}
    data = dict(
        initial=initial,
        parameters=asdict(shaft.p),
        substeps=shaft.substeps,
        input_rad=[],
        dial_rad=[shaft.dial],
    )
    original = shaft.step

    def step(angle, seconds=DT):
        if seconds != DT:
            raise ValueError("seated transmission changed its timestep")
        result = original(angle, seconds)
        data["input_rad"].append(angle)
        data["dial_rad"].append(shaft.dial)
        return result

    shaft.step = step
    try:
        yield data
    finally:
        del shaft.step


def extract(data, observations, knob):
    indices = [s["wrist_sample"] for s in observations]
    ds = np.array(data["dial_rad"])
    np.testing.assert_allclose(
        np.degrees(ds[indices]),
        [v["dial_deg"] for v in observations],
        atol=1e-8,
        rtol=0,
    )
    first = indices[0]
    last = first + round(0.8 / DT)
    if last >= len(ds):
        raise ValueError("recorded shaft trace ends before the optical interval")
    return dict(
        axis=knob,
        first_sample=first,
        step_ms=DT * 1000,
        dial_deg=np.degrees(ds[first : last + 1]).tolist(),
    )


def replay(data):
    shaft = Shaft(Parameters(**data["parameters"]), substeps=data["substeps"])
    for name, value in data["initial"].items():
        if name not in STATE or not math.isfinite(value):
            raise ValueError("invalid shaft starting state")
        setattr(shaft, name, value)
    assert data["initial"].keys() == set(STATE)
    output = [shaft.dial]
    for angle in data["input_rad"]:
        shaft.step(angle)
        output.append(shaft.dial)
    np.testing.assert_allclose(output, data["dial_rad"], atol=1e-10, rtol=0)
