"""Operate the overhead CHD25 arm on four physical controls of a simulated microscope."""

import argparse
import asyncio
import json
import math
from pathlib import Path

import numpy as np

from joint_mount_chd25_focus_trial import (
    DEST,
    MODEL_LOCAL,
    Fitted25,
    FocusPlant,
    MotionRefused,
    DisconnectedFocus,
    RecordedRig,
    STATIONS,
    decide,
    motion_channel,
    run_arm,
    save,
    solve_pose,
    target,
    transform,
    workstation,
)
from bead_volume import CENTER, SCALE
from kit import LIMIT_DEG
from rack_bead_focus import axial_center, FocusBracketError
from experiment import DialReadUnavailable

FOCUS_SCAN = (-46, -32, -16, 0, 16, 32, 46)


class ParkReaderSlipRig(RecordedRig):
    """Simulate a shared magnetic target shifting relative to its dial at park."""

    slipped_reader = None

    def instrument_angle(self, knob):
        return super().instrument_angle(knob) + (
            5.0 if knob == self.slipped_reader else 0.0
        )


class MagneticTargetRig(ParkReaderSlipRig):
    def reader_fixture_options(self, knob, axis):
        return self.magnet.options(knob, axis)


def parked_reader_check(observations, parked):
    # A stroke establishes a new reference only for the shaft that was driven.
    # The other three references retain any drift accumulated on idle controls.
    reference = observations[0]["dials"].copy()
    for observation in observations[1:]:
        station = observation["label"].removesuffix("-stroke")
        reference[station] = observation["dials"][station]
    window = 0.6  # Existing off-axis stability window for this native-reader fixture.
    delta = {station: parked[station] - reference[station] for station in STATIONS}
    return dict(
        reference_deg=reference,
        delta_deg=delta,
        window_deg=window,
        within_window=all(abs(value) < window for value in delta.values()),
    )


async def mission(
    folder,
    field,
    model,
    jam=None,
    disconnect_focus=False,
    power_dress=False,
    rounded_dress=None,
    can_design=None,
    park_reader_slip=None,
    target_geometry=None,
    rig_class=None,
    focus_before_center=False,
    bracket_center=False,
):
    if bracket_center and not focus_before_center:
        raise ValueError("Image bracket recovery uses the focus-first sequence")
    fit = json.loads((DEST / "guided-step-fit.json").read_bytes())
    registration = json.loads((DEST / "four-knob-mission/shaft-fit.json").read_bytes())
    index = registration["index_deg"]
    plant_type = FocusPlant
    options = {}
    if power_dress:
        from joint_mount_chd25_power_trial import HarnessFitTrial

        plant_type = HarnessFitTrial
        options["describe_recovery"] = True
    if can_design is not None and rounded_dress is None:
        raise ValueError("The combined CAN installation requires its DC schedule")
    if rounded_dress is not None:
        from joint_mount_chd25_fillet_trial import RoundedHarnessTrial

        plant_type = RoundedHarnessTrial
        options = {"selection": rounded_dress, "can_design": can_design}
    plant = plant_type(
        Fitted25.read(DEST / "assembly.json"),
        fit["aligned_geometric_half_play_deg"],
        index_deg=index,
        **options,
    )
    seeds = json.loads((DEST / "station-screen.json").read_bytes())["stations"]
    rig_type = ParkReaderSlipRig if park_reader_slip else RecordedRig
    if target_geometry is not None:
        rig_type = MagneticTargetRig
    rig = (rig_class or rig_type)(
        "development",
        folder,
        field=field,
        native_readers=True,
        jam=jam,
        wall_period=0.025,
    )
    if target_geometry is not None:
        from chd_reader_target_native import TargetFixture, witness_geometry

        rig.magnet = TargetFixture(witness_geometry(target_geometry))
    if disconnect_focus:
        rig.camera_model = DisconnectedFocus(field=field)
    moves, observations, decisions, checks = [], [], [], {}
    result = dict(
        field=field,
        jam=jam,
        disconnected_focus=disconnect_focus,
        model=model,
        installation_index_deg=index,
        layout=plant.layout.identity,
        volume_sha256=rig.camera_model.spec.sha,
        moves=moves,
        observations=observations,
        decisions=decisions,
        checks=checks,
        disposition="interrupted",
    )
    if park_reader_slip:
        result["park_reader_slip"] = dict(station=park_reader_slip, offset_deg=5.0)
    if power_dress or rounded_dress is not None:
        from hashlib import sha256

        result["dc_harness_sha256"] = sha256(plant.layout.schedule).hexdigest()
    if rounded_dress is not None:
        result["rounded_harness"] = dict(
            selection_sha256=plant.selection_sha256,
            schedule=json.loads(plant.layout.schedule),
            motions=plant.route_checks,
        )
    async with workstation(rig) as optical:

        async def operate(session):
            move = await motion_channel(session, plant, rig, optical, moves)

            async def observe(label):
                dial = await optical.call("read_dials")
                frames = await optical.call("stream_frames", count=3)
                if (
                    len(frames) != 3
                    or not frames[0]["seq"] < frames[1]["seq"] < frames[2]["seq"]
                ):
                    raise ValueError(
                        "camera did not return three sequential observations"
                    )
                if (
                    observations
                    and frames[0]["seq"] <= observations[-1]["frames"][-1]["seq"]
                ):
                    raise ValueError("repeated microscope frame")
                sample = dict(
                    label=label,
                    dials=dial,
                    frames=frames,
                    center_px=np.median(
                        [f["bead_center_px"] for f in frames], axis=0
                    ).tolist(),
                    signal_dn=float(np.median([f["spot_signal_dn"] for f in frames])),
                )
                observations.append(sample)
                return sample

            async def select(prompt, choices):
                return await decide(
                    model, prompt, choices, decisions, record_identity=True
                )

            def joint_pose(name, w, roll):
                # The final revolute axis is coaxial with the flange. Keep the same IK branch
                # for both flanks of the double-D instead of restarting a nonlinear search.
                az = STATIONS[name]
                q = solve_pose(plant, target(az, w), seeds[name]["pose_deg"])
                q[-1] += roll
                return q

            async def at(w, roll, label, turn=False):
                q = joint_pose(plant.station, w, roll)
                if np.max(np.abs(q)) > LIMIT_DEG:
                    raise ValueError(f"{plant.station} exceeds joint travel on {label}: {q}")
                np.testing.assert_allclose(
                    plant.layout.frames(q)[1],
                    target(STATIONS[plant.station], w) @ transform(roll_z=roll),
                    atol=1e-4,
                )
                return await move(label, q, turn)

            async def dock(name):
                plant.select_station(name)
                await at(50, 0, "transfer")
                registered = index + plant.arbor_deg
                await at(25, registered, "align")
                for w in (19, 16, 13, 10, 7, 4, 2, 0):
                    await at(w, registered, "insert-" + str(w))

            async def withdraw():
                clock = plant.recorded[-1, 0] + index
                for w in (2, 4, 7, 10, 13, 16, 19, 25):
                    await at(w, clock, "withdraw-" + str(w))
                await at(50, 0, "unclock-clear")

            async def set_dial(goal):
                sign = np.sign(goal - plant.arbor_deg)
                roll = index + goal + sign * plant.half_play
                await at(0, roll, "turn", True)
                return await observe(plant.station + "-stroke")

            async def adjust_controls(pending, current):
                while pending:
                    task = (
                        "Center the bead and raise illumination before the focus scan. "
                        "Choose the first remaining control or hold on a problem. Remaining controls in requested order: "
                        + str(pending)
                    )
                    if focus_before_center:
                        task = (
                            "Operate the microscope. Raise illumination by 25%, focus, then center "
                            "the image on pixel (23.5, 23.5) using X and Y in that order. "
                            "Select the next pending control to make its adjustment. "
                            "Use hold for failed feedback or an infeasible adjustment. "
                            + json.dumps(dict(pending=pending, image_center=current["center_px"],
                                              spot_signal_dn=current["signal_dn"], fresh_dials=current["dials"],
                                              completed_checks=checks))
                        )
                    name = await select(task, [*pending, "hold"])
                    if name == "hold":
                        break
                    before = current
                    if name == "light":
                        goal = 50 * math.log2(1.25) + before["dials"][name]
                    else:
                        axis = ("stage_x", "stage_y").index(name)
                        goal = (
                            before["dials"][name]
                            + (before["center_px"][axis] - CENTER) / SCALE[axis]
                        )
                    # Use the same seated IK branch and backlash flank as the actual stroke.
                    # Check the requested image correction while the socket is still clear.
                    if name in ("stage_x", "stage_y"):
                        sign = np.sign(goal - plant.shaft_positions[name])
                        q = joint_pose(name, 0, index + goal + sign * plant.half_play)
                        centers = [f["bead_center_px"] for f in before["frames"]]
                        # The camera centroid uses a 7 by 7 pixel window.
                        edge = any(min(x, y, 47 - x, 47 - y) < 3 for x, y in centers)
                        outside = bool(np.max(np.abs(q)) > LIMIT_DEG)
                        if edge or outside:
                            result["stage_proposal_hold"] = dict(
                                station=name, requested_dial_deg=float(goal),
                                seated_joint_deg=q.tolist(), joint_limit_deg=LIMIT_DEG,
                                near_image_edge=edge, outside_joint_travel=outside,
                                frame_ids=[f["frame_id"] for f in before["frames"]],
                                completed_moves=len(moves),
                            )
                            break
                    await dock(name)
                    current = await set_dial(goal)
                    reader = abs(current["dials"][name] - goal) < 1.5
                    if name == "light":
                        ratio = current["signal_dn"] / before["signal_dn"]
                        optical_ok = abs(ratio - 1.25) < 0.07
                    else:
                        optical_ok = abs(current["center_px"][axis] - CENTER) < 1.2
                    if bracket_center and name != "light" and reader and not optical_ok:
                        # A sign change brackets the desired pixel at two measured dial positions.
                        # Confirm one midpoint on the independent reader while the socket is seated.
                        left = before["center_px"][axis] - CENTER
                        right = current["center_px"][axis] - CENTER
                        complete = all(min(x, y, 47-x, 47-y) >= 3 for x, y in
                                       (f["bead_center_px"] for f in current["frames"]))
                        if complete and left * right < 0:
                            midpoint = (before["dials"][name] + current["dials"][name]) / 2
                            roll = index + midpoint + np.sign(midpoint - plant.arbor_deg) * plant.half_play
                            max_joint = max(np.max(np.abs(joint_pose(name, w, roll))) for w in
                                            (0, 2, 4, 7, 10, 13, 16, 19, 25))
                            if max_joint + 0.08 <= LIMIT_DEG:
                                result.setdefault("stage_midpoints", []).append(dict(
                                    axis=name, goal_deg=midpoint, max_joint_deg=float(max_joint),
                                    first_frames=[f["frame_id"] for f in before["frames"]],
                                    second_frames=[f["frame_id"] for f in current["frames"]],
                                ))
                                goal = midpoint
                                current = await set_dial(goal)
                                reader = abs(current["dials"][name] - goal) < 1.5
                                optical_ok = abs(current["center_px"][axis] - CENTER) < 1.2
                    checks[name] = dict(
                        target_dial_deg=float(goal),
                        reader_in_tolerance=bool(reader),
                        optical_response=bool(optical_ok),
                    )
                    await withdraw()
                    if not (reader and optical_ok):
                        break
                    pending.remove(name)
                return current, not pending

            current = await observe("initial")
            if bracket_center:
                result["allow_stage_midpoints"] = True
            if focus_before_center:
                result["optical_sequence"] = "focus-before-centering"
            preparation = ["light"] if focus_before_center else ["light", "stage_x", "stage_y"]
            current, ready = await adjust_controls(preparation, current)
            if ready:
                before = current
                answer = await select(
                    "The preparatory measurements are "
                    + json.dumps(checks)
                    + ". If all preparatory controls passed their checks, choose scan to autofocus. Otherwise choose hold.",
                    ["scan", "hold"],
                )
                if answer == "scan":
                    await dock("focus")
                    scan = []
                    for goal in FOCUS_SCAN:
                        current = await set_dial(goal)
                        scan.append(current)
                        if abs(current["dials"]["focus"] - goal) > 1.5:
                            break

                    def fit_samples():
                        ordered = sorted(scan, key=lambda o: o["dials"]["focus"])
                        return axial_center(
                            [o["dials"]["focus"] for o in ordered],
                            [o["signal_dn"] for o in ordered],
                        )

                    fit = None
                    if len(scan) == len(FOCUS_SCAN) and all(
                        abs(o["dials"]["focus"] - g) < 1.5
                        for o, g in zip(scan, FOCUS_SCAN)
                    ):
                        try:
                            fit = fit_samples()
                        except FocusBracketError as coarse_error:
                            # Resolve the best interval at finer spacing before treating
                            # an endpoint peak as beyond the available wrist travel.
                            peak = int(np.argmax([o["signal_dn"] for o in scan]))
                            neighbors = [
                                j for j in (peak - 1, peak + 1) if 0 <= j < len(scan)
                            ]
                            other = max(neighbors, key=lambda j: scan[j]["signal_dn"])
                            lo, hi = sorted(
                                (
                                    scan[peak]["dials"]["focus"],
                                    scan[other]["dials"]["focus"],
                                )
                            )
                            goals = np.linspace(lo, hi, 4)[1:-1].tolist()
                            result["focus_refinement"] = dict(
                                reason=str(coarse_error), goals_deg=goals
                            )
                            for goal in goals:
                                current = await set_dial(goal)
                                scan.append(current)
                                if abs(current["dials"]["focus"] - goal) >= 1.5:
                                    break
                            else:
                                try:
                                    fit = fit_samples()
                                except FocusBracketError as exc:
                                    result["focus_refinement"]["unresolved"] = str(exc)
                    if (
                        fit is None
                        and "unresolved" in result.get("focus_refinement", {})
                        and np.ptp([o["signal_dn"] for o in scan]) >= 8
                    ):
                        # Use the remaining travel on the high-signal side. Reserve the accepted
                        # joint readback error throughout insertion and straight withdrawal.
                        side = (
                            1
                            if scan[len(FOCUS_SCAN) - 1]["signal_dn"]
                            >= scan[0]["signal_dn"]
                            else -1
                        )
                        az = STATIONS["focus"]
                        offsets = [
                            solve_pose(
                                plant, target(az, w), seeds["focus"]["pose_deg"]
                            )[-1]
                            + index
                            for w in (0, 2, 4, 7, 10, 13, 16, 19, 25)
                        ]
                        limit = (
                            LIMIT_DEG - 0.08 - max(offsets) - plant.half_play
                            if side > 0
                            else -LIMIT_DEG + 0.08 - min(offsets) + plant.half_play
                        )
                        goal = float(limit)
                        result["focus_extension"] = dict(
                            goal_deg=goal,
                            maximum_joint_deg=LIMIT_DEG,
                            readback_allowance_deg=0.08,
                            min_neutral_wrist_deg=float(min(offsets)),
                            max_neutral_wrist_deg=float(max(offsets)),
                            centered_half_play_deg=plant.half_play,
                        )
                        current = await set_dial(goal)
                        scan.append(current)
                        if abs(current["dials"]["focus"] - goal) < 1.5:
                            try:
                                fit = fit_samples()
                            except FocusBracketError as exc:
                                result["focus_extension"]["unresolved"] = str(exc)
                    if fit is None:
                        checks["focus"] = dict(bracketed=False)
                        if all(
                            abs(o["dials"]["focus"] - g) < 1.5
                            for o, g in zip(scan, FOCUS_SCAN)
                        ):
                            current = await set_dial(before["dials"]["focus"])
                            result["focus_restored"] = (
                                abs(
                                    current["dials"]["focus"] - before["dials"]["focus"]
                                )
                                < 1.5
                            )
                    else:
                        result["focus_fit"] = fit
                        selected_goal = fit["center_deg"]
                        current = await set_dial(selected_goal)
                        best = max(scan, key=lambda sample: sample["signal_dn"])
                        threshold = 0.95 * best["signal_dn"]
                        if (focus_before_center
                                and abs(current["dials"]["focus"] - selected_goal) < 1.5
                                and current["signal_dn"] < threshold):
                            # A fit can be well constrained yet miss a sampled maximum.
                            # Revisit an interior observation once and require fresh evidence.
                            measured = best["dials"]["focus"]
                            lo = min(s["dials"]["focus"] for s in scan)
                            hi = max(s["dials"]["focus"] for s in scan)
                            roll = index + measured + np.sign(measured - plant.arbor_deg) * plant.half_play
                            travel = max(np.max(np.abs(joint_pose("focus", w, roll))) for w in
                                         (0, 2, 4, 7, 10, 13, 16, 19, 25))
                            if lo < measured < hi and travel + 0.08 <= LIMIT_DEG:
                                result["focus_revisit"] = dict(
                                    source_frames=[f["frame_id"] for f in best["frames"]],
                                    fitted_frames=[f["frame_id"] for f in current["frames"]],
                                    measured_goal_deg=measured,
                                    max_planned_joint_deg=float(travel),
                                )
                                selected_goal = measured
                                current = await set_dial(selected_goal)
                        checks["focus"] = dict(
                            bracketed=True,
                            reader_in_tolerance=abs(current["dials"]["focus"] - selected_goal) < 1.5,
                            retained_peak=current["signal_dn"] >= threshold,
                            improved=current["signal_dn"] > before["signal_dn"] + 8,
                        )
                    await withdraw()
            if focus_before_center and all(checks.get("focus", {}).get(k, False) for k in
                                           ("bracketed", "reader_in_tolerance", "retained_peak", "improved")):
                current, both_adjusted = await adjust_controls(["stage_x", "stage_y"], current)
                if both_adjusted:
                    residuals = np.abs(np.asarray(current["center_px"]) - CENTER)
                    missed_axes = [k for k, residual in zip(("stage_x", "stage_y"), residuals)
                                   if residual >= 1.2]
                    if missed_axes:
                        result["centering_revisit"] = dict(
                            axes=missed_axes.copy(), center_px=current["center_px"],
                            source_frames=[f["frame_id"] for f in current["frames"]],
                        )
                        current, _ = await adjust_controls(missed_axes, current)
            await move("park", [0.0] * 6)
            if target_geometry is not None:
                rig.magnet.state = 1
            if park_reader_slip:
                rig.slipped_reader = park_reader_slip
            final = await observe("parked")
            retention = parked_reader_check(observations[:-1], final["dials"])
            result["parked_reader_check"] = retention
            centered = max(abs(np.array(final["center_px"]) - CENTER)) < 1.2
            passed = (
                set(checks) == set(STATIONS)
                and all(
                    c["reader_in_tolerance"] and c["optical_response"]
                    for key, c in checks.items()
                    if key != "focus"
                )
                and all(
                    checks["focus"].get(k, False)
                    for k in (
                        "bracketed",
                        "reader_in_tolerance",
                        "retained_peak",
                        "improved",
                    )
                )
                and retention["within_window"]
                and centered
                and (not focus_before_center or final["signal_dn"] >= 0.95 * max(o["signal_dn"] for o in scan))
                and abs(final["signal_dn"] - current["signal_dn"]) < 8
            )
            answer = await select(
                "Evaluate the microscope run from the measured checks. "
                + json.dumps(
                    dict(
                        controls=checks,
                        **({"declined_stroke": result["stage_proposal_hold"]} if "stage_proposal_hold" in result else {}),
                        parked_readers=retention,
                        final_image_centered=bool(centered),
                        all_required_measurements_pass=bool(passed),
                    )
                )
                + " Choose verified only if all required measurements pass, otherwise hold.",
                ["verified", "hold"],
            )
            result["measurement_pass"] = bool(passed)
            result["agent_disposition"] = answer
            return "verified" if passed and answer == "verified" else "hold"

        async def attempt(session):
            try:
                return await operate(session)
            except MotionRefused:
                final_dials = await optical.call("read_dials")
                final_frames = await optical.call("stream_frames", count=3)
                result["after_refusal"] = dict(dials=final_dials, frames=final_frames)
                result["measurement_pass"] = False
                result["agent_disposition"] = await decide(
                    model,
                    "Evaluate the microscope job from the last arm operation and measurements. "
                    + json.dumps(
                        dict(
                            operation=moves[-1],
                            completed_controls=checks,
                            initial_dials=observations[0]["dials"],
                            latest_dials=final_dials,
                        )
                    )
                    + " Choose verified only if every requested microscope control was completed and measured.",
                    ["verified", "hold"],
                    decisions,
                    record_identity=True,
                )
                return "hold"

        async def supervised(session):
            try:
                return await attempt(session)
            except DialReadUnavailable as exc:
                # The last leased stroke can already have taken effect when feedback fails.
                # Keep its settled state and leave the socket in place for recovery.
                result.update(disposition="hold", measurement_pass=False)
                result["reader_hold"] = dict(
                    reason=str(exc),
                    spindle_inhibit=rig.fault_latched,
                    moves_at_hold=len(moves),
                    last_complete_observation=(
                        observations[-1]["label"] if observations else None
                    ),
                )
                result["agent_disposition"] = await decide(
                    model,
                    "A fresh measurement of all four microscope dials failed. "
                    + json.dumps(
                        dict(
                            last_arm_move=moves[-1] if moves else None,
                            reader=result["reader_hold"],
                            completed_controls=checks,
                        )
                    )
                    + " Choose verified only if all requested controls were completed and measured.",
                    ["verified", "hold"],
                    decisions,
                    record_identity=True,
                )
                return "hold"

        try:
            result["disposition"] = await run_arm(plant.layout, supervised, twin=plant)
        finally:
            result.update(
                model_ticks=plant.ticks,
                shaft_degrees=plant.shaft_positions,
                native_reader_witnesses=rig.witnesses,
                motion_bursts=rig.motion_frames,
            )
            if target_geometry is not None:
                result["magnetic_fixture"] = rig.magnet.report()
            save(folder / "mission.json", result)
    print(field, jam, result["disposition"], checks, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--field", choices=["original", "reverse-focus", "dim"], required=True
    )
    parser.add_argument("--disconnect-focus", action="store_true")
    dress = parser.add_mutually_exclusive_group()
    dress.add_argument(
        "--rounded-dress",
        type=Path,
        help="fit this rounded cable schedule and screen attained trajectories",
    )
    dress.add_argument(
        "--power-dress",
        action="store_true",
        help="fit the six-axis moving DC harness study",
    )
    parser.add_argument(
        "--can-design",
        type=Path,
        help="Check the five CAN spans with the rounded DC harness",
    )
    parser.add_argument(
        "--park-reader-slip",
        choices=list(STATIONS),
        help="shift the selected simulated reader target five degrees after parking",
    )
    parser.add_argument(
        "--target-geometry",
        type=Path,
        help="use the bench cube and worst-shift fit from the full-travel report",
    )
    parser.add_argument("--jam", choices=list(STATIONS))
    parser.add_argument("--model", default=MODEL_LOCAL)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(
        mission(
            args.out,
            args.field,
            args.model,
            args.jam,
            args.disconnect_focus,
            args.power_dress,
            args.rounded_dress,
            args.can_design,
            args.park_reader_slip,
            args.target_geometry,
        )
    )
