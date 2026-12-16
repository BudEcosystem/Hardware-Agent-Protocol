"""Exercise the normal Gemko dry-turret search and compare settled results with the independent plant."""

import argparse
import asyncio
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import tempfile

from triAct.design.rotary_geometry import (
    MOTOR_STEPS_PER_SPINDLE_TURN,
    MOTOR_STEPS_PER_TURRET_TURN,
)
from triAct.firmware.hub.load_fixture import plant_snapshot
from .drive_checkout import CAM, profiles
from .micrometer import JobCancelled
from .rack_survey import rack_instrument

FIT = Path(__file__).resolve().parents[1] / "design/service-fit/review/fit-limits.json"
NAME = "objective"
NOMINAL_ANGLE = {4: -90, 10: 0, 40: 90}


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def revised_profile(base):
    fit = json.loads(FIT.read_text())
    half = fit["one_sided_manufacturing_upper_angular_traversal_deg"]
    upstream = fit["output_reversal_degrees"]["mesh_limits"][1] + 2 * (
        half["dog"] + half["collar_DD"]
    )
    downstream = 2 * half["hex"]
    degree_per_pulse = 360 / MOTOR_STEPS_PER_SPINDLE_TURN
    up, down = (math.ceil(limit / degree_per_pulse) for limit in (upstream, downstream))
    note = {
        "basis": "Manufacturing-envelope planning case. Rotor to physical spindle and spindle to cup are rounded outwards independently. The sleeve is clamped to the spindle. Stand, grip and belt motion require measurement.",
        "fit_file": "triAct/design/service-fit/review/fit-limits.json",
        "fit_sha256": hashlib.sha256(FIT.read_bytes()).hexdigest(),
        "native_sha256": fit["native_sha256"],
        "upstream_deg": upstream,
        "downstream_deg": downstream,
        "output_degree_per_motor_pulse": degree_per_pulse,
        "unclamped_encoder_sleeve_separate_deg": 2 * half["wheel_and_sleeve_DD"],
    }
    return replace(base, backlash_pulses=up + down, upstream_backlash_pulses=up), note


async def property_value(device, key):
    ch = device.rack.channels[NAME]
    reading = (await ch.client.properties_read(ch.device, key, fresh=True)).observation
    require(reading.quality == "valid", f"Invalid {key} observation")
    return reading.value


async def refused_capture(device):
    try:
        await device.snap()
    except RuntimeError as error:
        reason = str(error)
        require(
            any(word in reason.lower() for word in ("settled", "moving", "indexing")),
            f"Unexpected reason for camera rejection: {reason}",
        )
        return reason
    raise AssertionError("Camera accepted an exposure during an incomplete turret move")


async def wait_for_active(device):
    async with asyncio.timeout(4):
        while not await property_value(device, "motor_permit"):
            await asyncio.sleep(0.004)


async def release_state(device):
    state = await property_value(device, "commissioned_state")
    require(
        state["vm_mv"] < 1000 and state["motor_permit"] is False,
        "Motor remained powered",
    )
    return state


async def seated_result(device, target, receipt, before):
    # The controller has already returned. This private read grades it and is
    # never supplied to find_seat, its move callback, or its feedback probe.
    ch = device.rack.channels[NAME]
    physical = plant_snapshot(ch.plant)
    state = await release_state(device)
    seat, independent = await device.turret_probe()
    lens = (await device.observe())["objective"]
    require(
        state["reference_valid"]
        and seat == lens == target
        and await device.drives_settled(),
        "Public camera identity, settled status or spindle reference disagrees",
    )
    angle = physical["knob_pulses"] * 360 / MOTOR_STEPS_PER_TURRET_TURN
    require(
        abs(angle - NOMINAL_ANGLE[target]) <= 0.25, "Knob outside optical registration"
    )
    require(
        state["absolute_pulses"]
        == physical["rotor_pulses"]
        == physical["commanded_pulses"],
        "Commanded pulse position differs from independent rotor",
    )
    require(
        state["spindle_model_pulses"] == physical["spindle_pulses"]
        and state["encoder_edges"] == round(physical["spindle_pulses"] * 17 / 75),
        "Settled spindle model or encoder disagrees with independent spindle",
    )
    require(
        physical["phase_alignment_steps"] == physical["blocked_phase_alignments"] == 0,
        "Unrequested rotor motion on re-engagement",
    )
    stations = receipt["stations"]
    stops = [row for item in stations for row in item["stops"]]
    for key in ("observation_id", "operation_id"):
        require(
            len({row[key] for row in stops}) == len(stops),
            f"Duplicate {key} during search",
        )
    require(
        all(
            row["rail_mv"] < 1000
            and state["lower"] <= row["position"] <= state["upper"]
            for row in stops
        ),
        "Search exceeded power or travel bounds",
    )
    require(
        all(
            s["target"] == s["witness"]["objective"]
            and s["witness"]["seated"]
            and s["witness"]["id"] == s["stops"][-1]["observation_id"]
            for s in stations
        ),
        "Station lacked a matching fresh optical seat",
    )
    child_ids = [s["operation_id"] for s in stops]
    last = receipt["last_move"]
    aggregate = receipt["result"]
    require(
        receipt["id"] not in child_ids
        and last["id"] == child_ids[-1]
        and receipt["child_operation_ids"] == child_ids
        and last["arguments"]["pulses"] == stops[-1]["pulses"],
        "Journey and individual pod receipts disagree about their identities or scopes",
    )
    require(
        aggregate["move_count"] == len(stops)
        and aggregate["start_absolute_pulses"] == before["absolute_pulses"]
        and aggregate["start_encoder_edges"] == before["encoder_edges"]
        and aggregate["raw_delta_edges"]
        == state["encoder_edges"] - before["encoder_edges"]
        and aggregate["delta_edges"]
        == aggregate["raw_delta_edges"] * before["encoder_sign"]
        and aggregate["gross_commanded_pulses"] == sum(abs(s["pulses"]) for s in stops)
        and receipt["arguments"]["pulses"]
        == sum(s["pulses"] for s in stops)
        == state["absolute_pulses"] - before["absolute_pulses"],
        "Journey aggregates disagree with independent start/end readings or per-stop commands",
    )
    identity = receipt["objective_identity"]
    require(
        identity["after"]["objective"] == target
        and identity["after"]["seated"]
        and len(
            {identity["after"]["id"], stops[-1]["observation_id"], independent["id"]}
        )
        == 3,
        "Final identity was not independently re-read",
    )
    return dict(
        target=target,
        journey={
            key: receipt[key]
            for key in (
                "id",
                "operation_key",
                "arguments",
                "effect",
                "result",
                "last_move",
                "child_operation_ids",
            )
        },
        public_endpoint={
            key: state[key]
            for key in (
                "absolute_pulses",
                "spindle_model_pulses",
                "encoder_edges",
                "play_flank_pulses",
                "vm_mv",
                "motor_permit",
            )
        },
        independent_rotor_spindle_knob=[
            physical[k] for k in ("rotor_pulses", "spindle_pulses", "knob_pulses")
        ],
        independent_knob_angle_deg=angle,
        seat_witness=independent,
        controller_identity=identity,
        stations=stations,
        released_stops=len(stops),
    )


async def tour(root, load, *, capture_gate=False):
    async with rack_instrument(
        root, 7, None, stand="gemko", drive_loads={5: load}
    ) as device:
        require((await device.turret_probe())[0] == 10, "Fixture did not begin at 10×")
        same = await device.objective(10)
        require(
            same["effect"] == "none"
            and same["objective_witness"]["objective"] == 10
            and same["objective_witness"]["seated"]
            and plant_snapshot(device.rack.channels[NAME].plant)["emitted_steps"] == 0,
            "Same-target request lacked a fresh optical witness or moved the rotor",
        )
        samples = []
        frames = []
        gates = {}
        if capture_gate:
            await device.set_optic("beam_path", "camera")
        for n, target in enumerate((4, 40, 10, 4, 40, 10)):
            before = await release_state(device)
            if capture_gate and n == 0:
                task = asyncio.create_task(device.objective(target))
                try:
                    await wait_for_active(device)
                    gates["powered_travel"] = {
                        "motor_permit": True,
                        "refusal": await refused_capture(device),
                    }
                finally:
                    receipt = await task
            elif capture_gate and n == 1:
                # Hold the authenticated optical probe during a settled intermediate
                # stop. No response or sample used by the controller is altered.
                original = device.turret_probe

                async def check_intermediate():
                    station, witness = await original()
                    if station == 10 and "intermediate_station" not in gates:
                        released = await release_state(device)
                        gates["intermediate_station"] = {
                            "station": station,
                            "vm_mv": released["vm_mv"],
                            "reported_settled": await device.drives_settled(),
                            "refusal": await refused_capture(device),
                        }
                    return station, witness

                device.turret_probe = check_intermediate
                try:
                    receipt = await device.objective(target)
                finally:
                    device.turret_probe = original
            else:
                receipt = await device.objective(target)
            samples.append(await seated_result(device, target, receipt, before))
            if capture_gate:
                frame, pixels, _ = await device.snap()
                require(
                    pixels.size and not any(f["frame"] == frame for f in frames),
                    "Stale frame identifier",
                )
                frames.append(
                    {
                        "frame": frame,
                        "objective": target,
                        "shape": list(pixels.shape),
                        "sha256": hashlib.sha256(pixels.tobytes()).hexdigest(),
                    }
                )
        for i in range(3):
            require(
                samples[i + 3]["released_stops"] <= samples[i]["released_stops"],
                "A fresh direction-specific revisit took more probes",
            )
            require(
                any(
                    s["reason"] == "recalled landing"
                    for leg in samples[i + 3]["stations"]
                    for s in leg["stops"]
                ),
                "Revisit never challenged a learned landing",
            )
        require(
            [s["target"] for s in samples[1]["stations"]] == [10, 40],
            "Skipped the intermediate dry station on a 4×→40× request",
        )
        if capture_gate:
            require(
                "intermediate_station" in gates
                and not gates["intermediate_station"]["reported_settled"],
                "Intermediate camera gate was never exercised",
            )
        return dict(
            upstream_pulses=load.upstream_backlash_pulses,
            downstream_pulses=load.downstream_backlash_pulses,
            native_fixture_sha256=device.digest,
            same_target=same["objective_witness"],
            tours=samples,
            exposure_checks=gates,
            settled_captures=frames,
            learned=dict(device.arrivals),
        )


async def wrong_hint(root, load):
    async with rack_instrument(
        root, 7, None, stand="gemko", drive_loads={5: load}
    ) as device:
        # Plausible, in-band, wrong by more than the narrow optical window.
        device.arrivals["4/-"] = -344
        before = await release_state(device)
        result = await seated_result(device, 4, await device.objective(4), before)
        stops = result["stations"][0]["stops"]
        require(
            any(
                s["position"] == -344
                and s["observed"] is None
                and s["reason"] == "recalled landing"
                for s in stops
            ),
            "Stale hint was not optically challenged",
        )
        require(
            any(s["reason"] == "rescan seat" for s in stops),
            "Skipped band was not safely searched",
        )
        require(
            device.arrivals["4/-"] != -344, "Failed optical hint remained authoritative"
        )
        return {"injected_directional_hint": -344, "recovered": result}


async def refused_move(device, target):
    try:
        await device.objective(target)
    except RuntimeError as error:
        return str(error)
    raise AssertionError("Unexpected lens-change success")


async def fault(root, load, kind):
    async with rack_instrument(
        root, 7, None, stand="gemko", drive_loads={5: load}
    ) as device:
        error = await refused_move(device, 40)
        ch = device.rack.channels[NAME]
        physical = plant_snapshot(ch.plant)
        state = await release_state(device)
        old = await device.turret_probe()
        denied = await refused_move(device, 40)
        require(plant_snapshot(ch.plant) == physical, "Faulted search repeated motion")
        require(
            old[0] == 10 and physical["knob_pulses"] == 0,
            "Incorrect optical seat following stationary failure",
        )
        raw = device.rack.fixture.connection.port(5).read()
        if kind == "stall":
            require(
                raw.fault == 5
                and physical["stalled_steps"] > 0
                and physical["spindle_pulses"] == 0,
                "Stall did not produce an upstream following fault",
            )
        else:
            require(
                raw.fault == 0
                and physical["slipped_steps"] > 0
                and "reader sees 10" in error,
                "Coupling slip was not rejected by independent optical observation",
            )
        return dict(
            error=error,
            denied_second_move=denied,
            independent_plant=physical,
            measured_pod_fault=raw.fault,
            measured_motor_rail_mv=state["vm_mv"],
            observed_lens=old[1],
            learned=dict(device.arrivals),
        )


async def cancellation(root, load):
    stop = False
    async with rack_instrument(
        root, 7, lambda: stop, stand="gemko", drive_loads={5: load}
    ) as device:
        await device.set_optic("beam_path", "camera")
        task = asyncio.create_task(device.objective(40))
        try:
            # Trigger solely from the public raw spindle encoder. Timing and the
            # exact partial position depend on scheduling of the native processes.
            async with asyncio.timeout(4):
                while (await property_value(device, "spindle_edges")) < 3:
                    if task.done():
                        await task
                        raise AssertionError("Motion ended before cancellation trigger")
                    await asyncio.sleep(0.004)
            stop = True
            try:
                await task
            except JobCancelled as error:
                message = str(error)
            else:
                raise AssertionError("Seek ignored an active cancellation")
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        state = await release_state(device)
        physical = plant_snapshot(device.rack.channels[NAME].plant)
        require(
            0 < physical["knob_pulses"] < 304
            and (await device.turret_probe())[0] is None,
            "Interrupted turret did not stop between stations",
        )
        require(
            not await device.drives_settled(),
            "Interrupted between-seat drive reported settled",
        )
        rejection = await refused_capture(device)
        stop = False
        denied = await refused_move(device, 40)
        require(
            plant_snapshot(device.rack.channels[NAME].plant) == physical,
            "Cancelled move was silently retried",
        )
        return dict(
            error=message,
            denied_second_move=denied,
            capture_refused=rejection,
            independent_partial_plant=physical,
            measured_motor_rail_mv=state["vm_mv"],
            exact_stop_position_is_scheduler_dependent=True,
        )


async def final_cancellation(root, load, *, during_fresh_read):
    stop = armed = False
    async with rack_instrument(
        root, 7, lambda: stop, stand="gemko", drive_loads={5: load}
    ) as device:
        original = device.turret_probe

        def at_landing(row):
            nonlocal stop, armed
            if row["observed"] == 40:
                armed = True
                stop = not during_fresh_read

        async def last_read():
            nonlocal stop
            result = await original()
            if armed and during_fresh_read:
                stop = True
            return result

        device.turret_probe = last_read
        device.turret_event = at_landing
        try:
            await device.objective(40)
        except JobCancelled as error:
            reason = str(error)
        else:
            raise AssertionError("Published lens change after a final cancellation")
        device.turret_probe = original
        require(
            armed and stop and not device.arrivals,
            "Canceled optical landing was published to memory",
        )
        actual = plant_snapshot(device.rack.channels[NAME].plant)
        optical, witness = await original()
        state = await release_state(device)
        require(optical == 40, "Test did not reach an independently seated barrel")
        stop = False
        denied = await refused_move(device, 40)
        require(
            plant_snapshot(device.rack.channels[NAME].plant) == actual,
            "Replayed cancelled landing",
        )
        return dict(
            boundary="during final optical read"
            if during_fresh_read
            else "following landing",
            cancellation=reason,
            physical_seat=witness,
            denied_second_move=denied,
            actual_rotor_spindle_knob=[
                actual[k] for k in ("rotor_pulses", "spindle_pulses", "knob_pulses")
            ],
            rail_mv=state["vm_mv"],
            learned=dict(device.arrivals),
        )


async def run(root):
    configured = profiles(CAM)
    revised, provenance = revised_profile(configured["seated"])
    evidence = {
        "evidence": "Native compiled carrier and pod firmware, independent simulated spindle mechanics and optical seats. Calibration, torque and optical response are synthetic.",
        "seed": 7,
        "optical_half_window_deg": 0.25,
        "routing": "Only the contiguous 4×, 10× and 40× dry stations.",
    }
    source_root = Path(__file__).resolve().parents[2]
    source_paths = [
        Path(__file__).resolve(),
        Path(__file__).with_name("rack_survey.py"),
        Path(__file__).with_name("turret_seek.py"),
        Path(__file__).with_name("drive_checkout.py"),
        source_root / "triAct/firmware/gateway.py",
        CAM,
    ]
    evidence["sources_sha256"] = {
        str(path.relative_to(source_root)): hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        for path in source_paths
    }
    evidence["base_load_assumptions"] = {
        k: v
        for k, v in vars(configured["seated"]).items()
        if k not in {"load_knots", "backlash_pulses", "upstream_backlash_pulses"}
    }
    for name, load in (
        ("original", configured["mechanical_play"]),
        ("cup_only", configured["cup_play_only"]),
        ("revised_geometry_planning", revised),
    ):
        evidence[name] = await tour(root / name, load, capture_gate=name == "original")
    evidence["revised_geometry_planning"]["geometry"] = provenance
    evidence["wrong_hint"] = await wrong_hint(
        root / "hint", configured["mechanical_play"]
    )
    for case, source in (("stall", "stalled"), ("slip", "slipped")):
        evidence[case] = await fault(root / case, configured[source], case)
    evidence["cancel"] = await cancellation(
        root / "cancel", configured["mechanical_play"]
    )
    evidence["final_cancellation"] = [
        await final_cancellation(
            root / f"final-{int(during)}",
            configured["cup_play_only"],
            during_fresh_read=during,
        )
        for during in (False, True)
    ]
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tu-check-") as tmp:
        report = asyncio.run(run(Path(tmp)))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(args.report)
