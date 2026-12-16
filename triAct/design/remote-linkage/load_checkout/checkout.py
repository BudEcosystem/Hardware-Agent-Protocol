"""Exercise calibrated Gemko linkages under downstream loads on the compiled nine-pod rack."""

import argparse
import asyncio
from dataclasses import asdict, replace
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(ROOT), str(HERE.parent)]
from load_envelope import slope  # noqa: E402
from triAct.console.rack_survey import INITIAL, rack_instrument  # noqa: E402
from triAct.console.remote_optics import (  # noqa: E402
    CAMERA_MM,
    OCULAR_MM,
    SEAT_MM,
    STEP_DEG,
    LinkageSettings,
    port_at,
)
from triAct.design import iris_geometry as iris  # noqa: E402
from triAct.firmware.hub.load_fixture import DriveLoad, plant_snapshot  # noqa: E402

CONTROLS = {7: "iris_pct", 8: "beam_path"}
# The plateau lies inside each stroke; force ramps over both shoulders.
DETENT = {7: (38, 45, 65, 70), 8: (18, 24, 37, 42)}
RADIUS = math.hypot(iris.FRONT_PIN_X_MM, iris.FRONT_PIN_Y_MM - iris.LEVER_AXIS_MM[1])
SETTINGS = LinkageSettings(INITIAL["iris_pct"])
LOW_FORWARD, LOW_REVERSE, STRONG_REVERSE = 0.10, 0.13, 0.30


def force(axis, position, forward, strong):
    if forward:
        return LOW_FORWARD
    if not strong:
        return LOW_REVERSE
    a, b, c, d = DETENT[axis]
    fraction = max(0.0, min(1.0, (position - a) / (b - a), (d - position) / (d - c)))
    return LOW_REVERSE + (STRONG_REVERSE - LOW_REVERSE) * fraction


def leverage(axis, position):
    control = CONTROLS[axis]
    wire, lever = slope(control, SETTINGS.angle(control, position))
    return wire if axis == 8 else abs(lever) * RADIUS


def profile(axis, strong=False, weak_cup=False):
    low, high = SETTINGS.windows[CONTROLS[axis]]
    knots = tuple(
        (
            p,
            force(axis, p, True, strong) * leverage(axis, p),
            force(axis, p, False, strong) * leverage(axis, p),
        )
        for p in range(low, high + 1)
    )
    return DriveLoad(
        basis="Synthetic downstream load. Terminal force times local travel per crank radian; motor capacities, grip and efficiencies are assumptions.",
        period_ms=4,
        motor_start_mNm=1.6,
        motor_running_mNm=1.5,
        gear_efficiency=0.8,
        spindle_turns_per_knob_turn=1.0,
        adapter_efficiency=0.8,
        grip_at_spindle_mNm=2.9 if weak_cup else 4.0,
        forward_breakaway_extra_mNm=0.0,
        reverse_breakaway_extra_mNm=0.0,
        backlash_pulses=0,
        load_knots=knots,
    )


def expected_obstruction(axis, load, start, end):
    """First pulse attempted from a knob coordinate where the modeled resistance wins."""
    direction = 1 if end > start else -1
    table = {row[0]: row[1 if direction > 0 else 2] for row in load.load_knots}
    for i, p in enumerate(range(start, end, direction)):
        reflected = table[p] / load.adapter_efficiency
        available = (
            (load.motor_running_mNm if i else load.motor_start_mNm)
            * 45
            / 17
            * load.gear_efficiency
        )
        failure = (
            "stall"
            if available <= min(reflected, load.grip_at_spindle_mNm)
            else "slip"
            if reflected >= load.grip_at_spindle_mNm
            else None
        )
        if failure:
            return dict(
                knob_pulses=p,
                crank_deg=SETTINGS.angle(CONTROLS[axis], p),
                lever_mm_per_rad=leverage(axis, p),
                resisting_force_N=table[p] / leverage(axis, p),
                knob_demand_mNm=table[p],
                spindle_reflected_mNm=reflected,
                available_spindle_mNm=available,
                grip_at_spindle_mNm=load.grip_at_spindle_mNm,
                failure=failure,
            )
    return None


def snapshot(dev, axis):
    control = CONTROLS[axis]
    raw = dev.rack.fixture.connection.port(axis).read()
    hub = dev.rack.fixture.connection.info()
    return {
        "plant": plant_snapshot(dev.rack.channels[control].plant),
        "spindle_encoder_edges": raw.encoder,
        "fault": int(raw.fault),
        "vm_mv": raw.vm_mv,
        "permit": bool(raw.permit),
        "hub_active_port": hub.active,
        "uid": raw.uid,
        "boot": raw.boot,
    }


def exposure_count(dev):
    return len(list(Path(dev.descriptor["raw_frames"]).glob("*.npy")))


async def capture(dev, label, frames, pixels, diagnostic=False):
    fid, array, op = await dev.snap()
    assert fid not in {row["frame_id"] for row in frames.values()}
    state = await dev.observe()
    key = label
    pixels[key] = array.copy()
    row = {
        "frame_id": fid,
        "operation": op["id"],
        "array_key": key,
        "sha256": hashlib.sha256(array.tobytes()).hexdigest(),
        "dimensions": list(array.shape),
        "dtype": str(array.dtype),
        "median_counts": float(np.median(array)),
        "p05_p95_counts": [float(v) for v in np.percentile(array, [5, 95])],
        "qualification": "diagnostic only"
        if diagnostic
        else "requested optical settings confirmed",
        "distal_state": {k: state[k] for k in INITIAL},
    }
    frames[label] = row
    return row


async def scenario(name, axis, strong, weak_cup, directory, pixels):
    loads = {
        i: profile(i, strong and i == axis, weak_cup and i == axis) for i in CONTROLS
    }
    frames = {}
    moves = []
    async with rack_instrument(
        directory, 7, None, stand="gemko", drive_loads=loads
    ) as dev:

        async def move(i, goal):
            ch = CONTROLS[i]
            before = snapshot(dev, i)
            op = await dev.set_optic(ch, goal)
            after = snapshot(dev, i)
            assert (
                after["vm_mv"] == after["hub_active_port"] == 0 and not after["permit"]
            )
            assert (
                after["plant"]["knob_pulses"]
                == op["linkage_setting"]["commissioned_coordinate_pulses"]
            )
            assert after["fault"] == 0 and op["result"]["vm_off_mv"] == 0
            moves.append(
                {
                    "axis": i,
                    "operation": op["id"],
                    "goal": goal,
                    "observed": op["linkage_setting"]["observed"],
                    "pulses": op["arguments"]["pulses"],
                    "start_knob": before["plant"]["knob_pulses"],
                    "witness": after,
                }
            )
            return op

        await dev.set_optic("brightness_pct", 35)
        await dev.set_optic("condenser_mm", 0)
        black = await capture(
            dev, name + "_initial_black_reference", frames, pixels, diagnostic=True
        )
        await move(8, "camera")
        camera40 = await capture(dev, name + "_camera_40", frames, pixels)
        assert camera40["median_counts"] > 100
        if not strong or axis == 7:
            await move(7, 100)
            opened = await capture(dev, name + "_open", frames, pixels)
            assert opened["median_counts"] > camera40["median_counts"] * 1.25
        result = {
            "fixture_digest": dev.digest,
            "successful_moves": moves,
            "frames": frames,
            "assumptions": {
                f"AX{i:02}": {
                    k: v
                    for k, v in asdict(load).items()
                    if k not in ("basis", "load_knots")
                }
                for i, load in loads.items()
            },
        }
        if not strong:
            await move(7, 20)
            narrow = await capture(dev, name + "_narrow", frames, pixels)
            await move(8, "ocular")
            dark = await capture(dev, name + "_ocular", frames, pixels)
            await move(8, "camera")
            restored = await capture(dev, name + "_camera_again", frames, pixels)
            assert (
                abs(dark["median_counts"] - black["median_counts"]) < 15
                and narrow["median_counts"] > dark["median_counts"] + 100
                and opened["median_counts"] > 2 * narrow["median_counts"]
            )
            assert abs(restored["median_counts"] - narrow["median_counts"]) <= max(
                5, 0.04 * narrow["median_counts"]
            )
            return result
        control = CONTROLS[axis]
        requested = 20 if axis == 7 else "ocular"
        prior = snapshot(dev, axis)
        goal, _ = SETTINGS.target(control, requested)
        predicted = expected_obstruction(
            axis, loads[axis], prior["plant"]["knob_pulses"], goal
        )
        assert predicted is not None
        number = exposure_count(dev)
        # Normal study ordering: the public set operation and independent distal
        # receipt must return before the camera can expose for this setting.
        try:
            await move(axis, requested)
            await capture(dev, name + "_requested", frames, pixels)
        except RuntimeError as exc:
            reason = str(exc)
        else:
            raise AssertionError("The obstructed setting was accepted")
        after = snapshot(dev, axis)
        plant = after["plant"]
        after_refusal_count = exposure_count(dev)
        assert after_refusal_count == number and name + "_requested" not in frames
        assert after["vm_mv"] == after["hub_active_port"] == 0 and not after["permit"]
        assert (
            plant["knob_pulses"] == predicted["knob_pulses"]
            and plant["knob_pulses"] != goal
        )
        optical = await dev.observe()
        settled = await dev.drives_settled()
        if predicted["failure"] == "stall":
            assert (
                after["fault"] == 5
                and plant["stalled_steps"] > 0
                and plant["slipped_steps"] == 0
            )
            assert (
                plant["spindle_pulses"] == plant["knob_pulses"]
                and abs(plant["commanded_pulses"] - plant["spindle_pulses"]) > 3
            )
        else:
            assert (
                after["fault"] == 0
                and plant["slipped_steps"] > 0
                and plant["stalled_steps"] == 0
            )
            assert (
                plant["spindle_pulses"] == goal
                and "failed its independent readback" in reason
            )
            try:
                await dev.set_optic(control, requested)
            except RuntimeError as exc:
                assert "fresh physical reference" in str(exc)
            else:
                raise AssertionError("Lost distal reference allowed a blind retry")
            assert snapshot(dev, axis) == after
        distal = dev.rack.scene.remote.output[control]
        if axis == 8:
            assert not settled and port_at(distal) is None
            try:
                await dev.snap()
            except RuntimeError as exc:
                raw_camera = str(exc)
            else:
                raise AssertionError("Selector between stations allowed exposure")
            assert exposure_count(dev) == number
        else:
            assert settled and optical[control] != requested
            raw_camera = "A separate diagnostic frame is available with the iris at its actual partial position."
            await capture(
                dev, name + "_partial_diagnostic", frames, pixels, diagnostic=True
            )
        result["return_challenge"] = {
            "axis": axis,
            "requested": requested,
            "target_pulses": goal,
            "start": prior,
            "forecast": predicted,
            "native_failure": reason,
            "at_stop": after,
            "distal_terminal_deg_or_mm": distal,
            "last_registered_optical_setting": optical[control],
            "optics_settled": settled,
            "source_frames_before_failed_request": number,
            "source_frames_after_failed_request": after_refusal_count,
            "qualified_new_exposures": 0,
            "raw_camera_probe": raw_camera,
        }
        return result


def backlash_profile():
    path = HERE.parents[1] / "service-fit/review/fit-limits.json"
    raw = path.read_bytes()
    fit = json.loads(raw)["output_reversal_degrees"]
    down = fit["nominal_handwheel_to_cup"] - fit["nominal_encoder_sleeve_to_shaft"]
    up = fit["nominal_with_mesh"] - down
    a, b = math.ceil(up / STEP_DEG), math.ceil(down / STEP_DEG)
    note = {
        "fit_limits_sha256": hashlib.sha256(raw).hexdigest(),
        "source_native": json.loads(raw)["native_sha256"],
        "nominal_full_output_reversal_deg": fit["nominal_with_mesh"],
        "upstream_deg": up,
        "downstream_deg": down,
        "upstream_pulses": a,
        "downstream_pulses": b,
        "total_pulses": a + b,
        "basis": "Ceiling applied separately in equivalent 0.85-degree output increments. Encoder sleeve remains clamped, with no additional sleeve slip. Native gaps start floor(width/2) from the negative flank.",
    }
    return replace(profile(8), upstream_backlash_pulses=a, backlash_pulses=a + b), note


async def backlash_case(directory):
    cfg, basis = backlash_profile()
    result = {
        "mechanical_basis": basis,
        "sensor_seat_tolerance_mm": SEAT_MM,
        "return_challenge_protocol": "Two separate fixtures. The normal setter stops at its first failed check. A separate isolated characterization uses three predeclared raw commands within the original commissioned 0…42 range and reads the distal position and motor-off witness after each.",
    }

    async def evidence(dev, target):
        port = dev.rack.scene.remote.output["beam_path"]
        snap = snapshot(dev, 8)
        pending = exposure_count(dev)
        assert (
            not snap["permit"]
            and snap["vm_mv"] == snap["fault"] == snap["hub_active_port"] == 0
        )
        assert not await dev.drives_settled() and port_at(port) is None
        try:
            await dev.snap()
        except RuntimeError as err:
            rejection = str(err)
        else:
            raise AssertionError("Unseated selector published a new camera exposure")
        assert exposure_count(dev) == pending
        return {
            "at_stop": snap,
            "requested_port": target,
            "pushrod_mm": port,
            "residual_to_requested_detent_mm": abs(
                port - ({"camera": CAMERA_MM, "ocular": OCULAR_MM}[target])
            ),
            "distal_observed_seat": port_at(port),
            "camera_refusal": rejection,
            "new_source_frames": 0,
        }

    async with rack_instrument(
        directory / "normal", 7, None, stand="gemko", drive_loads={8: cfg}
    ) as dev:
        try:
            await dev.set_optic("beam_path", "camera")
        except RuntimeError as e:
            assert "independent readback" in str(e)
            reason = str(e)
        else:
            raise AssertionError("Normal controller accepted the short camera approach")
        result["normal_first_approach"] = {
            **await evidence(dev, "camera"),
            "setting_refusal": reason,
        }
        assert "beam_path" in dev.unreferenced
    async with rack_instrument(
        directory / "characterization", 7, None, stand="gemko", drive_loads={8: cfg}
    ) as dev:
        rows = []
        for pulses, mark in ((42, "camera"), (-42, "ocular"), (42, "camera")):
            op = await dev.rack.move("beam_path", pulses)
            rec = await evidence(dev, mark)
            s = rec["at_stop"]["plant"]
            assert s["slipped_steps"] == s["stalled_steps"] == 0
            rows.append({"raw_operation": op["id"], "commanded_delta": pulses, **rec})
        assert rows[0]["pushrod_mm"] == rows[2]["pushrod_mm"]
        assert all(row["residual_to_requested_detent_mm"] > SEAT_MM for row in rows)
        result["independent_bounded_round_trip"] = rows
    return result


async def run(directory):
    pixels = {}
    cases = {}
    for name, axis, strong, weak in (
        ("light_load", 7, False, False),
        ("iris_detent", 7, True, False),
        ("selector_detent", 8, True, False),
        ("iris_detent_weak_grip", 7, True, True),
    ):
        cases[name] = await scenario(name, axis, strong, weak, directory / name, pixels)
        print(name, "passed", flush=True)
    lash = await backlash_case(directory / "geometric_play")
    print("geometric_play passed", flush=True)
    return {
        "geometric_play": lash,
        "source": "Independent checkout through the compiled pod and hub, BHMS operations, downstream optical plant and raw geometric-gauge captures. No physical stand measurements.",
        "leverage_source": "remote-linkage/load_envelope.py:slope; torque in N mm = mN m. AX07 uses iris lever angle derivative times its measured CAD arm length; AX08 uses axial selector travel derivative.",
        "iris_lever_radius_mm": RADIUS,
        "period_ms": 4,
        "microsteps_per_second": 250,
        "force_N": {
            "forward_drag": LOW_FORWARD,
            "reverse_drag": LOW_REVERSE,
            "strong_reverse_plateau": STRONG_REVERSE,
        },
        "detent_ramp_plateau_ramp_in_physical_knob_pulses": DETENT,
        "cases": cases,
    }, pixels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "review")
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        evidence, pixels = asyncio.run(run(Path(tmp)))
    arrays = args.out / "frames.npz"
    np.savez_compressed(arrays, **pixels)
    evidence["source_frame_archive_sha256"] = hashlib.sha256(
        arrays.read_bytes()
    ).hexdigest()
    (args.out / "checkout.json").write_text(json.dumps(evidence, indent=2) + "\n")


if __name__ == "__main__":
    main()
