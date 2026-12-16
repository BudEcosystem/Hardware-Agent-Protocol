"""Measure a virtual checkout jig on the compiled C transmission, independently of the agent."""

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(ROOT), str(HERE.parent / "load_checkout")]
from checkout import backlash_profile  # noqa: E402
from triAct.console.remote_optics import (  # noqa: E402
    CAMERA_MM,
    OCULAR_MM,
    SEAT_MM,
    STEP_DEG,
    LinkageSettings,
    port_at,
)
from triAct.design import beam_geometry as beam  # noqa: E402

OUT = ROOT / "triAct/console/review/beam-reference"


def write(name, data):
    (OUT / name).write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def run():
    load, basis = backlash_profile()
    domain = LinkageSettings(40).windows[
        "beam_path"
    ]  # dial at actual crank, only on this jig
    stops = HERE.parent / "beam/review/Stops-and-service.json"
    clear = json.loads(stops.read_text())["adjustable_stop_negative_controls"]
    legs, history = [], []
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "metrology"
        src = ROOT / "triAct/firmware"
        subprocess.run(
            [
                "cc",
                "-std=c11",
                "-I",
                str(src),
                str(HERE / "metrology.c"),
                str(src / "load_plant.c"),
                "-lm",
                "-o",
                str(exe),
            ],
            check=True,
        )
        with subprocess.Popen(
            [str(exe), *map(str, domain)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as jig:
            jig.stdin.write(load.encode().decode())
            for destination, direction in [("camera", 1), ("ocular", -1)] * 2:
                departed = False
                for n in range(1, 101):
                    jig.stdin.write(f"{direction}\n")
                    jig.stdin.flush()
                    motor, spindle, knob = map(int, jig.stdout.readline().split())
                    mm = beam.selector_travel_mm(beam.MIN_ANGLE_DEG + knob * STEP_DEG)
                    observed = port_at(mm)
                    history.append([motor, spindle, knob, mm, observed])
                    if observed is None:
                        if not departed:
                            departure = n
                        departed = True
                    if observed == destination and departed:
                        legs.append(
                            dict(
                                port=destination,
                                motor=motor,
                                first_transit_pulse=departure,
                                crank_deg=beam.MIN_ANGLE_DEG + knob * STEP_DEG,
                                pushrod_mm=mm,
                            )
                        )
                        break
                else:
                    raise ValueError("No port inside surveyed fixture travel.")
            jig.stdin.close()
            assert jig.wait() == 0
    mm_bounds = [OCULAR_MM, CAMERA_MM]
    # |dx/dtheta| decreases throughout this sector; using the left tangent is
    # conservative relative to the finite step, including at the ocular port.
    from math import asin, ceil, cos, radians, sin

    hard = min(v["commanded_endpoint_gap_mm"] for v in clear.values())
    scale = beam.CRANK_RADIUS_MM / beam.LOWER_Z
    extended_angle = asin(
        sin(radians(beam.CRANK_INDEX_DEG + beam.MIN_ANGLE_DEG))
        - clear["Ocular"]["commanded_endpoint_gap_mm"] / scale
    )
    max_step = ceil(100_000 * scale * cos(extended_angle) * radians(STEP_DEG)) / 100_000
    assert max_step < 2 * SEAT_MM and max_step < SEAT_MM + hard
    assert legs[0]["motor"] == legs[2]["motor"] and legs[1]["motor"] == legs[3]["motor"]
    write("load.json", {"AX08": asdict(load)})
    write(
        "metrology.json",
        {
            "columns": [
                "motor_pulses",
                "spindle_equivalent_pulses",
                "crank_equivalent_pulses",
                "selector_mm",
                "optical_port",
            ],
            "scope": "Independent simulated bench dial; inaccessible to the live controller.",
            "rows": history,
            "directional_arrivals": legs,
            "mechanical_basis": basis,
            "stop_geometry_sha256": hashlib.sha256(stops.read_bytes()).hexdigest(),
        },
    )
    write(
        "arrivals.json",
        [{k: leg[k] for k in ("port", "motor", "first_transit_pulse")} for leg in legs],
    )
    config = dict(
        format=1,
        scope="native-fixture-only",
        stand="Gemko synthetic reference stand / AX08 QA-1",
        mount="B01-B07 service-fit R1 / six-pulse test cartridge",
        uid="0123456789abcdef13579bd8",
        sensor="stand-optics-1",
        motor_window=[
            min(leg["motor"] for leg in legs),
            max(leg["motor"] for leg in legs),
        ],
        maximum_departure_pulses=max(leg["first_transit_pulse"] for leg in legs),
        upstream_width=load.upstream_backlash_pulses,
        initial_upstream_flank=load.upstream_backlash_pulses // 2,
        crank_angle_range_deg=[beam.MIN_ANGLE_DEG, beam.MAX_ANGLE_DEG],
        seat_centres_mm=mm_bounds,
        seat_half_width_mm=SEAT_MM,
        maximum_single_step_mm=max_step,
        physical_stop_beyond_seat_centre_mm=hard,
        dynamic_overshoot_mm=0.0,
        boundary_uncertainty_mm=0.0,
        evaluated_seat_to_seat_legs=len(legs),
        load_sha256=hashlib.sha256((OUT / "load.json").read_bytes()).hexdigest(),
        arrivals_sha256=hashlib.sha256(
            (OUT / "arrivals.json").read_bytes()
        ).hexdigest(),
        metrology_sha256=hashlib.sha256(
            (OUT / "metrology.json").read_bytes()
        ).hexdigest(),
    )
    write("registration.json", config)
    print(json.dumps(config, indent=2))


if __name__ == "__main__":
    run()
