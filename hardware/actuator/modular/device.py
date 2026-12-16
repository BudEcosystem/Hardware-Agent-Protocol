"""BHMS device for one assembled TriAct simulation. Start with a layout path."""

import argparse
import asyncio
import json
from functools import wraps
from inspect import iscoroutinefunction
import uuid
from threading import Event
from typing import Optional

import mujoco
import numpy as np
from bhms import Array, Canceled, DeviceFault, DeviceServer, OneOf, Range

from kit import LIMIT_DEG, Layout
from twin import Twin


def server_for(layout, state_dir=None, *, policy=None, tool_force_n=None, axial_camera_cable=False,
               stop_playback=False, inspection_station=None, holding_force_radius_n=0.0, stop_settings=None, assembly_scan=None):
    twin = Twin(layout, tool_force_n=tool_force_n, axial_camera_cable=axial_camera_cable,
                holding_force_radius_n=holding_force_radius_n)
    return server_for_twin(twin, state_dir, policy=policy, stop_playback=stop_playback,
                           inspection_station=inspection_station, stop_settings=stop_settings, assembly_scan=assembly_scan)


def server_for_twin(twin, state_dir=None, *, policy=None, stop_playback=False, inspection_station=None, stop_settings=None, assembly_scan=None, initial_positions=None):
    """Expose an initialized arm plant through the same leased HMS motion actions."""
    if stop_settings is not None and not stop_playback:
        raise ValueError("stop settings require simulated motion playback")
    layout = twin.layout
    commissioning = None
    if assembly_scan is not None:
        from assembly_scan.reader import Commissioning
        commissioning = assembly_scan if isinstance(assembly_scan, Commissioning) else Commissioning(layout, *assembly_scan)
        if commissioning.layout.identity != layout.identity:
            raise ValueError("scan was prepared for a different arm")
    home = [0.0] * layout.axes if initial_positions is None else list(initial_positions)
    layout.frames(home)
    twin.screen(twin.held_state(home), twin.state(home))
    holding_record = {}
    if twin.holding_force_radius_n:
        home_demands = twin.pose_holding_demands(home)
        twin.check_holding_demands(home_demands)
        holding_record.update(pose=home.copy(), end_nm=home_demands.tolist())
    # Each arm endpoint has a new authority after reboot. A retained plant can supply its measured start pose.
    device_id = f"triact-{layout.identity[:16]}-{uuid.uuid4().hex[:16]}"
    resource = device_id + "/motion"
    server = DeviceServer("triact-arm-twin", state_dir=state_dir, policy=policy)
    arm = server.device(
        device_id,
        name="TriAct modular arm simulator",
        resources=[resource],
        description="Simulated serial chain. Read assembly before requesting motion.",
        capabilities=["triact.arm.modular"],
        tags=["simulation"],
    )
    angles = Array(Range(-LIMIT_DEG, LIMIT_DEG, unit="deg"), min_items=layout.axes, max_items=layout.axes)
    xyz = Array(Range(-10000, 10000, unit="mm"), min_items=3, max_items=3)
    current = home
    # A fitted incremental sensor can expose coordinates only after its datum
    # is established. Keep the physical solver state continuous across registration.
    reference = getattr(twin, "joint_reference", None)
    if reference is not None and (layout.axes != 4 or layout.head or commissioning or inspection_station):
        raise ValueError("output registration is implemented for the four-axis pickup fixture")

    def reported(q):
        return reference.positions(q) if reference is not None else list(q)

    generation = 0
    workers = set()

    playback = None
    if stop_playback:
        from stop_playback import StopPlayback

        if hasattr(twin, "stop_playback_for"):
            playback = twin.stop_playback_for(arm, current, stop_settings)
        else:
            playback = StopPlayback(twin, current, stop_settings)

        @arm.property(evidence="simulated")
        def playback_phase() -> str:
            return playback.phase

        @arm.property(evidence="simulated")
        def stop_initial_positions() -> angles:
            if playback.last is None:
                raise ValueError("a stop simulation is required")
            return reported(playback.last["start_deg"])

        @arm.property(evidence="simulated")
        def stop_initial_velocities() -> Array(Range(unit="deg/s"), min_items=layout.axes, max_items=layout.axes):
            if playback.last is None:
                raise ValueError("a stop simulation is required")
            return playback.last["velocity_deg_s"]

        brake_settings = playback.settings.get("independent_brake") or {}
        witness_settings = brake_settings.get("transfer_witness")
        if witness_settings is not None:

            @arm.property(evidence="simulated")
            def stop_transfer_measurement() -> str:
                if playback.last is None or playback.phase not in ("settled", "fault"):
                    raise ValueError("a terminal instrumented stop is required")
                result = playback.last["result"]
                brake = result["independent_brake"]
                rows = brake["witness_samples"]
                last = rows[-1] if rows else {}
                drive = result["retained_drive"]
                chain = witness_settings.get("bridges") or {}
                return json.dumps(
                    dict(
                        phase=playback.phase,
                        reason=drive["release_reason"],
                        motor_off_s=drive["motor_off_s"],
                        open_challenge_samples=len(brake["open_proof"]),
                        certificate=chain.get("calibration_sha256"),
                        sample=last.get("packet"),
                        bounds=last.get("bounds"),
                        accepted=last.get("accepted", False),
                    )
                )

        if layout.head:
            @arm.property(evidence="simulated")
            def stop_camera_excursion() -> Range(unit="mm"):
                if playback.last is None:
                    raise ValueError("a completed camera stop simulation is required")
                return float(playback.last["result"]["peak_excursion_mm"]["sensor"])


    @arm.property(evidence="reported")
    def assembly() -> str:
        return layout.identity

    @arm.property(evidence="reported")
    def modules() -> Array(str):
        """Ordered primitives from base to tool. Each @ angle is the fixed mounting clock at that module. Consult joint_positions for the moving axes."""
        return [f"{kind}@{90 * clock}deg" for kind, clock in layout.modules]

    async def read_installation_epoch(expected=None):
        # A disconnected USB controller may consume its entire read deadline.
        # Keep the playback and cancellation loops running during that read.
        if hasattr(commissioning.contact, "current"):
            return await asyncio.to_thread(commissioning.require, expected)
        return commissioning.require(expected)

    if commissioning is not None:
        @arm.property(evidence="simulated")
        async def installation_evidence() -> str:
            try:
                await read_installation_epoch()
            except ValueError as exc:
                return json.dumps(dict(admitted=False, reason=str(exc), **({"mismatch":commissioning.mismatch} if commissioning.mismatch else {})))
            return json.dumps(dict(admitted=True, **commissioning.receipt))

    async def require_installation(expected=None):
        if commissioning is not None:
            try:
                return await read_installation_epoch(expected)
            except ValueError as exc:
                raise DeviceFault(str(exc), effect="none", proof="assembly verification withheld motion") from exc

    def registered_measurement(getter):
        """Bracket a new geometry-dependent observation with the installed service epoch."""
        if commissioning is None:
            return getter
        asynchronous = iscoroutinefunction(getter)

        @wraps(getter)
        async def sample():
            epoch = await read_installation_epoch()
            value = await getter() if asynchronous else getter()
            await read_installation_epoch(epoch)
            return value

        return sample

    if layout.joint_inertias:

        @arm.property(evidence="reported")
        def rotor_serials() -> Array(str):
            return [j.serial for j in layout.joint_inertias]

        @arm.property(evidence="simulated")
        def modeled_rotor_inertias() -> Array(
            Range(unit="kg.m2"), min_items=layout.axes, max_items=layout.axes
        ):
            return twin.model.dof_armature.tolist()

    @arm.property(evidence="simulated")
    def joint_positions() -> angles:
        """Current powered-axis angles in degrees, in base-to-tool order. A passive link or elbow contributes no moving axis."""
        return reported(current)

    @arm.property(evidence="simulated")
    @registered_measurement
    def tool_center() -> xyz:
        return (1000 * twin.state(reported(current)).site("tcp").xpos).tolist()

    if inspection_station is not None:
        @arm.property(evidence="simulated")
        def settled_motion_id() -> str:
            settled = inspection_station.settled
            return settled[0] if settled else ""

    if layout.head:
        @arm.property(evidence="reported")
        def minimum_sensor_ramp() -> Range(unit="s"):
            return twin.minimum_sensor_ramp_s

        @arm.property(evidence="reported")
        def tool_model() -> str:
            return layout.tool_model

        @arm.property(evidence="simulated")
        @registered_measurement
        def optical_sensor_mm() -> xyz:
            return (1000 * twin.state(current).site("sensor").xpos).tolist()

    if twin.camera_cable:
        @arm.property(evidence="reported")
        def camera_cable_model() -> str:
            return twin.camera_cable.model

    if layout.guided_camera_deg_per_m:
        @arm.property(evidence="reported")
        def elbow_design() -> str:
            return "R45-guide-A"

        @arm.property(evidence="reported")
        def cable_torsion_rating() -> Range(unit="deg/m"):
            return layout.guided_camera_deg_per_m

        @arm.property(evidence="reported")
        def cable_span_lengths() -> Array(Range(unit="mm")):
            return list(twin.camera_cable.lengths)

        @arm.property(evidence="reported")
        def cable_span_limits() -> Array(Range(unit="deg")):
            return twin.camera_cable.budgets

        @arm.property(evidence="simulated")
        @registered_measurement
        def cable_span_twists() -> Array(Range(unit="deg")):
            return twin.camera_cable.twists(current)

    elif twin.camera_cable:
        @arm.property(evidence="reported")
        def cable_free_length() -> Range(unit="mm"):
            return twin.camera_cable.free_mm

        @arm.property(evidence="reported")
        def cable_twist_limit() -> Range(unit="deg"):
            return twin.camera_cable.twist_budget_deg

        @arm.property(evidence="simulated")
        @registered_measurement
        def cable_twist() -> Range(unit="deg"):
            return sum(current)

    if twin.holding_force_radius_n:
        @arm.property(evidence="reported")
        def holding_force_radius_n() -> Range(unit="N"):
            return twin.holding_force_radius_n

        @arm.property(evidence="simulated")
        @registered_measurement
        def bearing_equivalent_load_bound_n() -> Array(Range(unit="N"), min_items=layout.axes, max_items=layout.axes):
            """Static equivalent output-bearing load bound at the current physical pose, in joint order."""
            return twin.bearing_load_bounds(twin.state(current))[3].tolist()

        @arm.property(evidence="simulated", timeout_ms=5000)
        @registered_measurement
        async def worst_static_holding_nm() -> Array(Range(unit="N.m"), min_items=layout.axes, max_items=layout.axes):
            pose = current.copy()
            if pose == holding_record["pose"]:
                return holding_record["end_nm"].copy()
            result = await asyncio.to_thread(twin.pose_holding_demands, pose)
            if current != pose:
                raise ValueError("arm moved during holding-load evaluation")
            return result.tolist()

        @arm.property(evidence="simulated")
        def last_move_peak_static_holding_nm() -> Array(Range(unit="N.m"), min_items=layout.axes, max_items=layout.axes):
            if "peak_nm" not in holding_record:
                raise ValueError("a completed bounded-load move is required")
            return holding_record["peak_nm"].copy()

    if layout.rigid_tool:
        @arm.property(evidence="simulated")
        @registered_measurement
        def working_point_mm() -> xyz:
            """Working point of the installed tool in arm base coordinates."""
            return (1000 * twin.state(reported(current)).site("work_point").xpos).tolist()

    if twin.loaded or twin.holding_force_radius_n:
        @arm.property(evidence="simulated")
        @registered_measurement
        def applied_world_force_n() -> Array(Range(unit="N"), min_items=3, max_items=3):
            return twin.world_wrench(twin.state(current))[0].tolist()

        @arm.property(evidence="simulated")
        @registered_measurement
        def applied_world_couple_nm() -> Array(Range(unit="N.m"), min_items=3, max_items=3):
            return twin.world_wrench(twin.state(current))[1].tolist()

        @arm.property(evidence="simulated")
        @registered_measurement
        def load_point_mm() -> xyz:
            return (1000 * twin.load_point(twin.state(current))).tolist()

    def motion(fn):
        return arm.action(
            fn,
            effect="reversible",
            idempotency="absolute",
            requires_lease=True,
            cancel="supported",
            on_lease_loss="cancel",
            completion_evidence="reported",
            max_duration_ms=90000 if playback else 30000,
        )

    async def apply_target(ctx, target, ticket, pose_goal=None, sensor_segment=None, synchronized=False, installation_epoch=None, encoder_boot=None):
        if ctx.cancelled.is_set() or ticket != generation:
            raise Canceled(effect="none", detail="simulation interrupted")
        installation_epoch = await require_installation(installation_epoch)
        if playback and playback.phase not in ("idle", "settled"):
            raise DeviceFault(f"Cannot start motion while playback is {playback.phase}", effect="none", proof="new motion did not start")
        if inspection_station is not None:
            try:
                inspection_station.begin_move()
            except ValueError as exc:
                raise DeviceFault(str(exc), effect="none", proof="arm motion withheld") from exc
        settled = None
        abort = Event()
        workers.add(abort)

        async def watch_cancel():
            if inspection_station is None and commissioning is None:
                await ctx.cancelled.wait()
            else:
                while not ctx.cancelled.is_set() and (inspection_station is None or inspection_station.moving_clear()):
                    if commissioning is not None:
                        try:
                            await read_installation_epoch(installation_epoch)
                        except ValueError:
                            break
                    await asyncio.sleep(0.01)
            abort.set()

        watcher = asyncio.create_task(watch_cancel())
        try:
            await ctx.running()
            samples = [] if playback else None
            candidate_holding = {}
            try:
                finished = await asyncio.to_thread(
                    twin.move,
                    current.copy(),
                    target,
                    abort,
                    samples=samples,
                    sensor_tracking=synchronized or (pose_goal is not None and pose_goal[0] == "sensor"),
                    sensor_segment=sensor_segment,
                    holding_record=candidate_holding,
                )
            except InterruptedError as exc:
                raise Canceled(
                    effect="none",
                    detail="simulated motion interrupted during preflight",
                ) from exc
            except ValueError as exc:
                raise DeviceFault(
                    str(exc),
                    effect="none",
                    proof="trajectory rejected before publishing pose",
                ) from exc
            if inspection_station is not None and not inspection_station.moving_clear():
                raise DeviceFault("parked clearance lost during arm preflight", effect="none",
                                  proof="simulated pose withheld")
            await require_installation(installation_epoch)
            if ticket != generation or ctx.cancelled.is_set() or ctx.remaining_ms <= 0:
                raise Canceled(effect="none", detail="simulated trajectory discarded before publishing pose")
            if pose_goal is not None:
                site_name, destination, orientation = pose_goal
                site = finished.site(site_name)
                actual_q, error = np.empty(4), np.empty(3)
                mujoco.mju_mat2Quat(actual_q, site.xmat.ravel())
                mujoco.mju_subQuat(error, np.asarray(orientation), actual_q)
                if site_name == "sensor":
                    pos_mm, angle_deg = .005, .005
                    detail = "sensor missed the 5 µm or 0.005 degree rigid-pose allowance"
                else:
                    pos_mm, angle_deg = .25, .05
                    detail = "working point missed the 0.25 mm or 0.05 degree pose allowance"
                if np.linalg.norm(1000 * site.xpos - destination) > pos_mm or np.linalg.norm(error) > np.deg2rad(angle_deg):
                    raise DeviceFault(detail, effect="none", proof="candidate trajectory discarded before publishing")
            if reference is not None:
                try:
                    reference.require_target_boot(encoder_boot)
                except ValueError as exc:
                    raise DeviceFault(f"preflight authorization changed: {exc}", effect="none", proof="motion withheld") from exc
            if playback:
                await playback.play(samples, abort)
                if commissioning is not None:
                    try:
                        await read_installation_epoch(installation_epoch)
                    except ValueError as exc:
                        raise DeviceFault(str(exc), effect="unknown", proof="installation lost during playback") from exc
                if inspection_station is not None and not inspection_station.moving_clear():
                    raise DeviceFault("inspection clearance lost in playback", effect="unknown")
            current[:] = np.degrees(finished.qpos).tolist()
            settled = current.copy()
            if twin.holding_force_radius_n:
                holding_record.update(pose=settled.copy(), **candidate_holding)
                for prop, value in (
                    ("holding_force_radius_n", twin.holding_force_radius_n),
                    ("worst_static_holding_nm", candidate_holding["end_nm"]),
                    ("last_move_peak_static_holding_nm", candidate_holding["peak_nm"]),
                ):
                    if await ctx.verify(prop) != value:
                        settled = None
                        raise DeviceFault("Holding-load readback unavailable after move", effect="unknown")
            return settled
        finally:
            if inspection_station is not None:
                inspection_station.end_move(ctx.operation_id, settled)
            abort.set()
            workers.discard(abort)
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)

    async def verify_settled(ctx, result):
        if inspection_station is not None:
            local_id = await ctx.verify("settled_motion_id")
            if local_id != ctx.operation_id:
                raise DeviceFault("settling receipt superseded", effect="unknown")
        return result

    if inspection_station is not None:
        @arm.action(effect="none", idempotency="relative", requires_lease=True,
                    cancel="supported", on_lease_loss="cancel", completion_evidence="reported",
                    max_duration_ms=1000)
        async def verify_stationary_hold(ctx, configuration: OneOf(layout.identity), source_stop: str) -> str:
            # A spent inspection ID may be renewed only while its original hold remains intact.
            ticket = generation
            clock = asyncio.get_running_loop().time
            before = await ctx.verify("joint_positions")
            started = clock()
            inspection_station.require_consumed_stop(source_stop, before)
            await asyncio.sleep(0.05)
            after = await ctx.verify("joint_positions")
            if ctx.cancelled.is_set() or ticket != generation or workers or after != before:
                raise DeviceFault("stationary hold interrupted", effect="none", proof="no motion requested")
            inspection_station.confirm_hold(source_stop, after, ctx.operation_id)
            await verify_settled(ctx, after)
            return json.dumps(dict(source_stop=source_stop, confirmed_stop=ctx.operation_id,
                                   first_deg=before, last_deg=after,
                                   elapsed_ms=(clock()-started)*1000, evidence="simulated"))

    async def run_joint_move(ctx, target, synchronized, encoder_boot=None):
        if reference is not None:
            try:
                reference.require_target_boot(encoder_boot)
                target = reference.plant_target(current, target)
            except ValueError as exc:
                raise DeviceFault(str(exc), effect="none", proof="motion inhibited before preflight") from exc
        result = await apply_target(ctx, target, generation, synchronized=synchronized, encoder_boot=encoder_boot)
        if reference is not None and (reference.encoder_boot != encoder_boot or reference.zero is None):
            raise DeviceFault("encoder reference changed before motion readback", effect="unknown",
                              partial="simulated trajectory executed; new datum required to verify pose")
        return await verify_settled(ctx, reported(result))

    if getattr(twin, "seated_increment_deg", None) is not None:
        next_step = uuid.uuid4().hex

        @arm.property(evidence="reported")
        def next_stroke_id() -> str:
            if next_step is None:
                raise ValueError("previous stroke still executing")
            return next_step

        @motion
        async def move_to(
            ctx, configuration: OneOf(layout.identity), target: angles, stroke_id: str,
            synchronized: bool = False, encoder_boot: str = ""
        ) -> angles:
            nonlocal next_step
            if stroke_id != next_step:
                raise DeviceFault("stroke identifier is stale", effect="none", proof="queued motion withheld")
            next_step = None
            try:
                return await run_joint_move(ctx, target, synchronized, encoder_boot)
            finally:
                next_step = uuid.uuid4().hex
    elif reference is None:
        @motion
        async def move_to(
            ctx, configuration: OneOf(layout.identity), target: angles, synchronized: bool = False
        ) -> angles:
            return await run_joint_move(ctx, target, synchronized)
    else:
        @motion
        async def move_to(
            ctx, configuration: OneOf(layout.identity), target: angles, encoder_boot: str, synchronized: bool = False
        ) -> angles:
            return await run_joint_move(ctx, target, synchronized, encoder_boot)

    if layout.axes == 6:
        quaternion = Array(Range(-1, 1, unit="1"), min_items=4, max_items=4)

        @arm.property(evidence="simulated")
        @registered_measurement
        def flange_quaternion() -> quaternion:
            result = np.empty(4)
            mujoco.mju_mat2Quat(result, twin.state(current).site("tcp").xmat.ravel())
            return result.tolist()

        async def place(ctx, position_mm, quaternion_wxyz, site, tolerance_um=None):
            ticket = generation
            installation_epoch = await require_installation()
            if inspection_station is not None:
                try:
                    inspection_station.require_parked()
                except ValueError as exc:
                    raise DeviceFault(str(exc), effect="none", proof="inverse move withheld") from exc
            try:
                target = await asyncio.to_thread(
                    twin.solve_pose, current.copy(), position_mm, quaternion_wxyz, site
                )
            except ValueError as exc:
                raise DeviceFault(
                    str(exc), effect="none", proof="inverse kinematics declined target"
                ) from exc
            goal = (site, position_mm, quaternion_wxyz) if site in ("sensor", "work_point") else None
            segment = (position_mm, tolerance_um) if tolerance_um is not None else None
            result = await apply_target(ctx, target, ticket, goal, segment, installation_epoch=installation_epoch)
            return await verify_settled(ctx, result)

        @motion
        async def move_flange(
            ctx,
            configuration: OneOf(layout.identity),
            position_mm: xyz,
            quaternion_wxyz: quaternion,
        ) -> angles:
            return await place(ctx, position_mm, quaternion_wxyz, "tcp")

        if layout.rigid_tool:
            @motion
            async def move_working_point(
                ctx, configuration: OneOf(layout.identity), position_mm: xyz, quaternion_wxyz: quaternion,
            ) -> angles:
                """Place the installed working point with the specified clocked tool orientation."""
                return await place(ctx, position_mm, quaternion_wxyz, "work_point")

        if layout.head:
            @motion
            async def move_sensor(
                ctx, configuration: OneOf(layout.identity), position_mm: xyz, quaternion_wxyz: quaternion,
                path_tolerance_um: Optional[Range(0, unit="um")] = None,
            ) -> angles:
                """Place the sensor in its base frame. Optional path tolerance bounds distance from the requested line segment."""
                return await place(ctx, position_mm, quaternion_wxyz, "sensor", path_tolerance_um)

    @arm.on_stop(evidence="reported", max_duration_ms=5000 if playback else 1000)
    async def stop(ctx):
        nonlocal generation
        generation += 1
        if reference is not None:
            reference.stop_generation += 1
        if inspection_station is not None:
            inspection_station.settled = None
            inspection_station.last_stop = None
            if inspection_station.active:
                inspection_station.stopped = True
        for abort in workers:
            abort.set()
        if playback:
            await playback.stop()

    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("layout")
    parser.add_argument("--listen", default="stdio")
    parser.add_argument("--assembly-scan", nargs=3, metavar=("FRAMES", "SERVICE_EPOCH", "INSTALLATION"), help="require the commissioned optical flange scan for every move")
    parser.add_argument("--stop-playback", action="store_true", help="play admitted moves in simulator time and integrate controlled stops")
    parser.add_argument("--axial-camera-cable", action="store_true")
    parser.add_argument("--tool-force-n", type=float, nargs=3, metavar=("FX", "FY", "FZ"))
    parser.add_argument("--holding-force-radius-n", type=float, default=0.0,
                        help="bound static holding torque and output-bearing loads for tool-force perturbations up to this magnitude in N")
    args = parser.parse_args()
    try:
        server = server_for(
            Layout.read(args.layout),
            tool_force_n=args.tool_force_n,
            holding_force_radius_n=args.holding_force_radius_n,
            axial_camera_cable=args.axial_camera_cable,
            stop_playback=args.stop_playback,
            assembly_scan=args.assembly_scan,
        )
    except ValueError as exc:
        parser.error(str(exc))
    server.run(args.listen)
