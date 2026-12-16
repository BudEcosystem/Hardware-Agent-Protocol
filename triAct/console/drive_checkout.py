"""Compare spindle receipts with independent optical motion on the Gemko dry turret."""

import argparse
import asyncio
import csv
from dataclasses import replace
import json
from pathlib import Path
import tempfile

from triAct.design.rotary_geometry import POD_PITCH_RADIUS_MM, TURRET_PITCH_RADIUS_MM
from triAct.firmware.hub.load_fixture import DriveLoad, plant_snapshot
from .rack_survey import rack_instrument

CAM = (
    Path(__file__).resolve().parents[1]
    / "design/drive-load/review/ax05-spring-load.csv"
)


def profiles(path):
    with path.open() as f:
        rows = csv.DictReader(f)
        # Add 0.7 mN·m assumed stand drag to the opposing spring work at each sample.
        knots = tuple(
            (
                int(row["motor_pulse"]),
                0.7 + float(row["forward_resisting_mNm"]),
                0.7 + float(row["reverse_resisting_mNm"]),
            )
            for row in rows
        )
    guided = DriveLoad(
        basis="Relieved OR1 spring geometry plus synthetic 0.7 mN·m turret drag. Motor start/run, grip, breakaway and transmission efficiencies are test assumptions.",
        period_ms=4,
        motor_start_mNm=1.7,
        motor_running_mNm=1.8,
        gear_efficiency=0.84,
        spindle_turns_per_knob_turn=TURRET_PITCH_RADIUS_MM / POD_PITCH_RADIUS_MM,
        adapter_efficiency=0.86,
        grip_at_spindle_mNm=4.5,
        forward_breakaway_extra_mNm=0.2,
        reverse_breakaway_extra_mNm=0.25,
        backlash_pulses=0,
        load_knots=knots,
    )
    return {
        "seated": guided,
        # 0.949° gear + 8.001° dogs + 1.954° D collar upstream of the
        # 96-edge spindle readhead; 4.706° cup hex downstream. At 0.85° per
        # equivalent motor pulse, outward rounding gives 13 and 6 pulses.
        "mechanical_play": replace(
            guided, backlash_pulses=19, upstream_backlash_pulses=13
        ),
        "cup_play_only": replace(guided, backlash_pulses=6),
        "stalled": replace(guided, forward_breakaway_extra_mNm=100),
        "slipped": replace(guided, grip_at_spindle_mNm=0.1),
    }


async def run(directory, cam=CAM):
    result = {
        "evidence": "Native nine-pod BHMS fixture, simulated winding, spindle and optics. No powered stand measurement.",
        "assumptions": {},
        "scenarios": {},
    }
    for name, load in profiles(cam).items():
        result["assumptions"][name] = {
            k: v for k, v in vars(load).items() if k != "load_knots"
        }
        result["assumptions"][name]["downstream_backlash_pulses"] = (
            load.downstream_backlash_pulses
        )
        async with rack_instrument(
            directory / name,
            7,
            None,
            stand="gemko",
            drive_loads={5: load},
            objective_search=False,
        ) as device:
            ch = device.rack.channels["objective"]
            check = result["scenarios"][name] = {}
            if name == "seated":
                actions = []
                for target in (4, 40, 10):
                    moving = asyncio.create_task(device.objective(target))
                    try:
                        async with asyncio.timeout(3):
                            while not device.rack.scene.pending:
                                if moving.done():
                                    await moving
                                    raise AssertionError("No physical move observed")
                                await asyncio.sleep(0.002)
                        assert not await device.drives_settled()
                        try:
                            await device.snap()
                        except RuntimeError as error:
                            assert "settled" in str(error) or "moving" in str(error), (
                                str(error)
                            )
                        else:
                            raise AssertionError(
                                "Camera accepted an exposure during turret travel"
                            )
                    finally:
                        receipt = await moving
                    physical = plant_snapshot(ch.plant)
                    readback = (await device.observe())["objective"]
                    assert (
                        physical["rotor_pulses"]
                        == physical["spindle_pulses"]
                        == physical["knob_pulses"]
                        == device.rack.scene.detents[target]
                    )
                    assert physical["engagements"] == len(actions) + 1
                    assert (
                        physical["phase_alignment_steps"]
                        == physical["blocked_phase_alignments"]
                        == 0
                    )
                    assert readback == target and receipt["result"]["vm_off_mv"] == 0
                    actions.append(
                        {
                            "objective": readback,
                            "pulses": receipt["arguments"]["pulses"],
                            "plant": physical,
                        }
                    )
                await device.snap()
                check.update(moves=actions, blocked_exposures=len(actions))
                # The former 106-pulse command turns the turret only about 29.5 degrees.
                await device.rack.move("objective", 106)
                assert not await device.drives_settled()
                check["old_command"] = plant_snapshot(ch.plant)
                await device.rack.move("objective", -106)
                assert (
                    await device.drives_settled()
                    and (await device.observe())["objective"] == 10
                )
            elif name in ("mechanical_play", "cup_play_only"):
                try:
                    await device.objective(40)
                except RuntimeError as error:
                    check["error"] = str(error)
                else:
                    raise AssertionError(
                        "Mechanically unseated turret received a completed objective receipt."
                    )
                physical = plant_snapshot(ch.plant)
                pod = device.rack.fixture.connection.port(5).read()
                upstream = int(name == "mechanical_play") * 7
                assert pod.fault == 0 and not pod.permit and pod.vm_mv == 0
                assert (
                    physical["rotor_pulses"] == 324
                    and physical["phase_alignment_steps"] == 0
                )
                assert physical["upstream_backlash_steps"] == upstream
                assert physical["downstream_backlash_steps"] == 3
                assert physical["spindle_pulses"] == 324 - upstream
                assert physical["knob_pulses"] == 321 - upstream
                assert physical["backlash_steps"] == upstream + 3
                assert not await device.drives_settled()
                if upstream:
                    assert "spindle" in check["error"].lower(), check["error"]
                else:
                    assert "failed to seat" in check["error"], check["error"]
                check.update(
                    plant=physical,
                    encoder_edges=pod.encoder,
                    failure_witness="spindle endpoint"
                    if upstream
                    else "objective seat",
                    firmware_fault=pod.fault,
                    rail_mv=pod.vm_mv,
                    blocked_after_unseated_travel=True,
                )
            else:
                try:
                    await device.objective(40)
                except RuntimeError as error:
                    check["error"] = str(error)
                else:
                    raise AssertionError(
                        "A failed coupling was reported as a lens change"
                    )
                physical = plant_snapshot(ch.plant)
                pod = device.rack.fixture.connection.port(5).read()
                check.update(
                    plant=physical,
                    observed_lens=(await device.observe())["objective"],
                    firmware_fault=pod.fault,
                    motor_permit=pod.permit,
                    rail_mv=pod.vm_mv,
                )
                assert check["observed_lens"] == 10 and physical["knob_pulses"] == 0
                assert not pod.permit and pod.vm_mv == 0
                if name == "stalled":
                    assert (
                        pod.fault == 5
                        and physical["stalled_steps"] > 0
                        and physical["spindle_pulses"] == 0
                    )
                else:
                    try:
                        await device.objective(40)
                    except RuntimeError as error:
                        assert "fresh seated lens reference" in str(error)
                    else:
                        raise AssertionError(
                            "Repeated spindle motion after evidenced coupling slip"
                        )
                    assert plant_snapshot(ch.plant) == physical
                    assert "failed to seat" in check["error"]
                    assert (
                        pod.fault == 0
                        and physical["slipped_steps"]
                        == physical["spindle_pulses"]
                        == 324
                    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        evidence = asyncio.run(run(Path(tmp)))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(evidence, indent=2) + "\n")
    print(args.report)
