"""Forward model of a CHD focus insertion interrupted with powered output feedback."""

import json
import mujoco
import numpy as np
from bhms import DeviceFault
from joint_mount_chd_engaged_stop import Effort, delayed_stop, measure
from joint_mount_chd_trial import candidate_scene
from joint_mount_chd_precision import OUT, matrix
from kit import ROOT
from rack_stop import StopPath
from pickup_rack import radial, target
from pickup_dimensions import RADIUS, HEIGHT, LENGTH
from kit import transform
from stop_playback import StopPlayback
from twin import DT

COUNT = 2 * np.pi / 65536
CONTROL = 0.004


def command_clock(
    stop_arrival_ms, expiry_ms, velocity_frames, *, origin_ms=None, clock_error_ms=0
):
    """Receive queued CAN frames on 4 ms edges. Source times use receiver clock units."""
    if stop_arrival_ms < 0 or expiry_ms is not None and expiry_ms <= 0:
        raise ValueError("invalid simulated drive timing")
    if clock_error_ms < 0 or (origin_ms is not None and expiry_ms is None):
        raise ValueError(
            "an origin-referenced timer needs a finite expiry and clock bound"
        )
    last_seq = 0
    # The last source command at interruption has mapped time zero.
    deadline = (
        None
        if expiry_ms is None
        else expiry_ms - (clock_error_ms if origin_ms is not None else 0)
    )
    events = []
    period_ms = round(1000 * CONTROL)
    queue = iter(sorted(velocity_frames.items()))
    frame = next(queue, None)
    for now in range(0, stop_arrival_ms + period_ms, period_ms):
        if now >= stop_arrival_ms:
            return dict(time_ms=now, cause="stop received", events=events)
        if deadline is not None and now >= deadline:
            return dict(time_ms=now, cause="local command expired", events=events)
        while frame is not None and frame[0] <= now:
            arrival, seq = frame
            fresh = seq > last_seq
            next_deadline = None if expiry_ms is None else arrival + expiry_ms
            event = dict(clock_ms=now, sequence=seq)
            if arrival != now:
                event["arrival_ms"] = arrival
            if origin_ms is not None:
                origin = origin_ms.get(arrival)
                # Unknown, impossible or expired origin cannot extend the stop horizon.
                fresh = (
                    fresh and origin is not None and origin <= arrival + clock_error_ms
                )
                if fresh:
                    next_deadline = min(
                        next_deadline, origin + expiry_ms - clock_error_ms
                    )
                    fresh = now < next_deadline
                event.update(
                    origin_ms=origin,
                    retained_deadline_ms=next_deadline if fresh else deadline,
                )
            elif next_deadline is not None:
                fresh = fresh and now < next_deadline
            event["accepted"] = fresh
            events.append(event)
            if fresh:
                last_seq, deadline = seq, next_deadline
            frame = next(queue, None)
    raise AssertionError("stop edge missing")


def indices(g):
    near = g["nose"] >= -20
    entry = abs(g["free"] + 30) <= 0.30
    cross = np.flatnonzero(np.diff(g["free"] >= -30))
    entry[cross] = entry[cross + 1] = True
    return dict(
        inlet=entry & (g["entry"] < 0),
        lateral=near & (g["lateral"] > 0.25),
        tilt=near & (g["tilt"] > 0.25),
        flats=near & ((g["phase"] > 2) | (g["combined"] > 0.28)),
        socket_floor=near & (g["floor"] <= 0),
        drive=g["effort"] > 28,
    )


def powered_run(
    twin,
    initial,
    velocity,
    settings,
    *,
    step_s=DT,
    foundation=(),
    registration=None,
    on_trajectory=None,
    residual_tolerance_nm=0.002,
):
    if not np.isfinite(residual_tolerance_nm) or residual_tolerance_nm <= 0:
        raise ValueError("contact tolerance must be positive and finite")
    if step_s <= 0 or not np.isclose(CONTROL / step_s, round(CONTROL / step_s)):
        raise ValueError("the integration timestep must divide the control cycle")
    xml = candidate_scene(twin.layout, twin.stations)[0]
    model = mujoco.MjModel.from_xml_string(xml)
    model.opt.timestep = step_s
    name = settings["knob"]
    angle = twin.stations[name]
    shaft_deg = twin.arbor_roll[name]
    remote_ms = settings["stop_delay_ms"]
    # Sequence zero was accepted just before interruption. Repeated old
    # velocity frames reach the bench controller while the stop is delayed.
    frames = dict.fromkeys(range(4, remote_ms, 4), 0)
    origins = None
    if settings.get("relay_republishes_last_command"):
        # Separate transport frames reuse the final application command from t=0.
        frames = {arrival: seq for seq, arrival in enumerate(range(3, remote_ms, 4), 1)}
        if settings.get("honor_source_expiry", True):
            origins = dict.fromkeys(frames, 0)
    clock = command_clock(
        remote_ms,
        settings["local_expiry_ms"],
        frames,
        origin_ms=origins,
        clock_error_ms=settings.get("clock_error_ms", 0),
    )
    delay = clock["time_ms"]
    pos, vel, acc = delayed_stop(
        np.deg2rad(initial), np.deg2rad(velocity), delay, 180, dt=step_s
    )
    hold = int(round(0.30 / step_s))
    pos = np.vstack((pos, np.repeat(pos[-1:], hold, axis=0)))
    tail = np.zeros((hold, model.nv))
    vel, acc = np.vstack((vel, tail)), np.vstack((acc, tail))
    # Past bottom contact a free-arm integration has no physical meaning.
    # Bound the calculation just beyond the predicted rigid face crossing and
    # accept the truncated observation only when the loaded geometry trips.
    station_axis = radial(angle)
    shaft_tip = (RADIUS - 18.15) * station_axis + [0, 0, HEIGHT]
    rigid = mujoco.MjData(model)
    truncated = False
    for i, qref in enumerate(pos):
        rigid.qpos[:] = qref
        mujoco.mj_kinematics(model, rigid)
        site = rigid.site("tcp")
        clearance = (shaft_tip - site.xpos * 1000) @ site.xmat.reshape(3, 3)[:, 2] - 40
        if clearance < -0.30:
            pos, vel, acc = pos[: i + 1], vel[: i + 1], acc[: i + 1]
            truncated = True
            break
    effort = Effort(model, xml)
    parts = {p: matrix(OUT, p) for p in ("stator-carrier", "rotor-adapter")}
    fe = json.loads((ROOT / "generated/stiffness.json").read_bytes())
    parts.update({k: np.array(v[-1]["compliance"]) for k, v in fe["parts"].items()})

    def contact(q, v, a):
        drive, output = effort.evaluate(q, v, a)
        # Use sliding friction while advancing and static equilibrium at rest.
        # Keep the loaded contact relation continuous in space within each mode.
        active = np.flatnonzero(np.max(abs(vel), axis=1) > 1e-5)

        def solve_slice(sl, slide):
            return measure(
                twin.layout,
                angle,
                name,
                "insert",
                shaft_deg,
                0,
                q[sl],
                drive[sl],
                output[sl]
                / twin.layout.mount_properties["simulated_motor"]["gear_nm_rad"],
                parts,
                slide_override=slide,
                foundation=foundation,
                registration=registration,
                root_wrench=on_trajectory is not None,
            )

        cut = active[-1] + 1 if len(active) else 0
        slices = [
            solve_slice(sl, slide)
            for sl, slide in ((slice(0, cut), 1), (slice(cut, None), 0))
            if len(q[sl])
        ]
        return {k: np.concatenate([s[k] for s in slices]) for k in slices[0]}

    nominal = contact(pos, vel, acc)
    stride = round(CONTROL / step_s)

    def forward(refq, refa, loads, tangent_q, tangent_a):
        d = mujoco.MjData(model)
        d.qpos[:], d.qvel[:] = pos[0], vel[0]
        data = []
        applied = np.empty_like(pos)
        inverse_mass = np.eye(model.nv)
        for i in range(len(pos)):
            d.qfrc_applied[:] = 0
            mujoco.mj_forward(model, d)
            if i % stride == 0:
                # Output encoder PD, ideal velocity observer and interval feedforward.
                qhat = np.rint(d.qpos / COUNT) * COUNT
                requested = (
                    acc[i : i + stride].mean(axis=0)
                    + 225 * (pos[i] - qhat)
                    + 30 * (vel[i] - d.qvel)
                )
                motor = np.empty(len(qhat))
                mujoco.mj_mulM(model, d, motor, requested)
                motor += d.qfrc_bias - d.qfrc_passive - nominal["external"][i]
                d.ctrl[:] = np.clip(motor, -28, 28)
            mujoco.mj_forward(model, d)
            if d.nefc:
                raise ValueError("unmodeled joint constraint in CHD stop")
            # Locally solve contact torque and output acceleration together.
            mujoco.mj_solveM(model, d, inverse_mass, np.eye(model.nv))
            rhs = (
                loads[i]
                + tangent_q[i] @ (d.qpos - refq[i])
                + tangent_a[i] @ (d.qacc - refa[i])
            )
            applied[i] = np.linalg.solve(
                np.eye(model.nv) - tangent_a[i] @ inverse_mass, rhs
            )
            d.qfrc_applied[:] = applied[i]
            mujoco.mj_forward(model, d)
            data.append([d.qpos.copy(), d.qvel.copy(), d.qacc.copy(), d.ctrl.copy()])
            mujoco.mj_step(model, d)
        return np.array(data).transpose(1, 0, 2), applied

    q, v, a = pos, vel, acc
    g = nominal
    residuals = []
    for _ in range(12):
        ref = g["external"]
        tangent_q, tangent_a = [], []
        for axis in np.eye(model.nv):
            tangent_q.append((contact(q + 1e-6 * axis, v, a)["external"] - ref) / 1e-6)
            tangent_a.append(
                (contact(q, v, a + 0.001 * axis)["external"] - ref) / 0.001
            )
        trajectory, applied = forward(
            q, a, ref, np.stack(tangent_q, axis=2), np.stack(tangent_a, axis=2)
        )
        q, v, a, drive = trajectory
        g = contact(q, v, a)
        residual = float(np.max(abs(g["external"] - applied)))
        residuals.append(residual)
        if residual < residual_tolerance_nm:
            break
    else:
        raise ValueError(f"CHD stop contact residual history in Nm: {residuals}")
    checks = indices(g)
    observer = StopPath(twin, None)
    stop_fault = None
    end = len(q) - 1
    for k in range(len(q)):
        observer.observe(q[k], k * step_s)
        bad = [name for name, flags in checks.items() if flags[k]]
        if observer.failure or bad:
            stop_fault = dict(
                time_s=k * step_s,
                violations=bad,
                rigid=observer.failure,
                axial_margin_mm=float(g["floor"][k]),
            )
            end = k
            break
    # At first predicted contact the free-motion plant loses validity. Publish
    # the last observed pre-contact pose and require reconciliation.
    if truncated and stop_fault is None:
        raise ValueError(
            "rigid contact horizon exhausted without a loaded contact witness"
        )
    valid = end if stop_fault is None else max(0, end - 1)
    if on_trajectory is not None:
        precontact = slice(0, end + 1 if stop_fault is None else end)
        on_trajectory(
            q[precontact],
            v[precontact],
            a[precontact],
            g["external_at_root"][precontact],
        )
    samples = np.arange(0, valid + 1, stride)
    counts = np.rint(q[samples] / COUNT).astype(int)
    window = samples >= len(q) - 1 - round(0.080 / step_s)
    span = np.ptp(counts[window], axis=0).tolist() if window.any() else None
    rest = bool(
        stop_fault is None
        and window.sum() >= 20
        and max(span) <= 1
        and np.max(abs(np.rad2deg(v[-round(0.080 / step_s) :]))) < 0.1
    )
    last = samples[-1]
    _, zero = twin.layout.frames(target(angle, seated=True, roll=0))
    cad_from_world = transform(x=-LENGTH, z=HEIGHT, pitch=90) @ np.linalg.inv(zero)
    witnesses = []
    for k in sorted(set((0, last, end))):
        world = np.eye(4)
        world[:3, :3] = g["R"][k]
        world[:3, 3] = g["x"][k]
        witnesses.append(
            dict(
                time_s=k * step_s,
                tool_to_station=(cad_from_world @ world).tolist(),
                roll_deg=shaft_deg,
                floor_bound_mm=float(g["floor"][k]),
            )
        )
    return dict(
        cad_witnesses=witnesses,
        final_position_deg=np.rad2deg(counts[-1] * COUNT).tolist(),
        final_velocity_deg_s=np.rad2deg(v[last]).tolist(),
        effective_delay_ms=delay,
        command_clock=clock,
        settings=settings,
        phase_failure=stop_fault,
        powered_rest=rest,
        encoder_sample_s=CONTROL,
        encoder_count_span=span,
        observed_until_s=float(last * step_s),
        sample_s=step_s,
        load_residual_nm=residual,
        load_iterations=len(residuals),
        peak_drive_nm=float(abs(drive[: end + 1]).max()),
        min_floor_margin_mm=float(g["floor"][: end + 1].min()),
        peak_lateral_mm=float(g["lateral"][: end + 1].max()),
        encoder_counts=counts.tolist(),
        time_s=(samples * step_s).tolist(),
        commands_nm=drive[samples].tolist(),
        axial_margin_mm=g["floor"][samples].tolist(),
        lateral_mm=g["lateral"][samples].tolist(),
        start_deg=list(initial),
        trigger_velocity_deg_s=np.asarray(velocity).tolist(),
    )


class PoweredPlayback(StopPlayback):
    def __init__(self, twin, current, settings, arm):
        super().__init__(twin, current, settings)

        @arm.property(evidence="simulated")
        def pickup_stop_observation() -> str:
            if self.last is None:
                if self.phase == "fault":
                    return json.dumps(
                        dict(
                            phase="fault",
                            powered_rest=False,
                            last_encoder_deg=None,
                            first_failure="stop integration produced no verified sample",
                        )
                    )
                raise ValueError("stop evidence is unavailable")
            r = self.last["result"]
            return json.dumps(
                dict(
                    phase=self.phase,
                    first_failure=r["phase_failure"],
                    powered_rest=r["powered_rest"],
                    last_encoder_deg=r["final_position_deg"],
                    witnessed_until_s=r["observed_until_s"],
                    drive_power="on",
                )
            )

    def solve_stop(self, initial, velocity):
        return powered_run(self.twin, initial, velocity, self.settings)

    def validate_stop(self, run):
        if not run["powered_rest"]:
            raise DeviceFault(
                "CHD powered standstill could not be verified",
                partial="simulated motion occurred before the stop",
                hint="reconcile the socket and arm position",
            )
