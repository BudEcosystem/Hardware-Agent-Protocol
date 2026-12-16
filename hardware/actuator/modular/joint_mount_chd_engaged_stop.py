"""Replay delayed, powered stops inside the socket guide on the signed CHD episode."""

import json
import mujoco
import numpy as np
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from joint_mount_chd_precision import matrix
from joint_mount_chd_trial import candidate_chain, candidate_scene
from joint_mount_guide_contact import Guide, solve
from kit import ROOT
from pickup_dimensions import HEIGHT, RADIUS
from pickup_guide_geometry import ENTRY
from pickup_rack import radial, target
from twin import DT, Twin

FOLDER = OUT / "simulation/13000"
DEST = FOLDER / "engaged-stops"


def delayed_stop(q, v, delay_ms, rate_deg_s2, *, dt=DT):
    """Hold trigger velocity during the delay, then decelerate the axes together."""
    wait = int(round(delay_ms / (1000 * dt)))
    if delay_ms < 0 or not np.isclose(wait * 1000 * dt, delay_ms) or rate_deg_s2 <= 0:
        raise ValueError("delay must be a nonnegative tick multiple and rate positive")
    braking = max(1, int(np.ceil(max(abs(v)) / np.deg2rad(rate_deg_s2) / dt)))
    time = np.arange(wait + braking + 1)[:, None] * dt
    elapsed = np.maximum(0, time - wait * dt)
    duration = braking * dt
    speed = v * (1 - elapsed / duration)
    position = q + time * v - 0.5 * elapsed**2 * v / duration
    acceleration = np.zeros_like(position)
    acceleration[wait:-1] = -v / duration
    return position, speed, acceleration


class Effort:
    """Separate drive demand from inertial torque transmitted through the gearbox."""

    def __init__(self, model, xml):
        self.model = model
        self.d = mujoco.MjData(model)
        self.linkage = mujoco.MjModel.from_xml_string(xml)
        self.linkage.dof_armature[:] = 0
        self.linkage.dof_damping[:] = 0
        self.linkage.dof_frictionloss[:] = 0
        self.bodies = mujoco.MjData(self.linkage)
        self.static = mujoco.MjData(self.linkage)

    def evaluate(self, pos, vel, acc):
        drive = np.empty_like(pos)
        output = np.empty_like(pos)
        for i, (q, v, a) in enumerate(zip(pos, vel, acc, strict=True)):
            for model, data in ((self.model, self.d), (self.linkage, self.bodies)):
                data.qpos[:] = q
                data.qvel[:] = v
                data.qacc[:] = a
                mujoco.mj_inverse(model, data)
            self.static.qpos[:] = q
            mujoco.mj_forward(self.linkage, self.static)
            drive[i] = self.d.qfrc_inverse
            output[i] = self.bodies.qfrc_inverse - self.static.qfrc_bias
        return drive, output


def measure(
    layout,
    angle,
    name,
    mode,
    roll,
    sign,
    pos,
    drive,
    windup,
    parts,
    *,
    slide_override=None,
    foundation=(),
    registration=None,
    root_wrench=False,
):
    axis = radial(angle)
    pose, C, J = candidate_chain(layout, pos - windup, parts, foundation=foundation)
    if registration is not None:
        pose, C, J = registration.correct(pos - windup, pose, C, J)
    guide = Guide(
        stiffness_n_mm=100, friction=0.30, radial_gap_mm=0.06, center_yz_mm=(0.05, 0)
    )
    load = [0, 10, 0] if name == "focus" else [10, 1, 0]
    g = solve(
        pose,
        C,
        J,
        np.zeros_like(pos),
        axis,
        load,
        0.004,
        guide,
        slide={"insert": 1, "withdraw": -1, "turn": 0}[mode]
        if slide_override is None
        else slide_override,
        spin=sign if mode == "turn" else 0,
        nonlinear_reference_gear=False,
    )
    z = g["R"][:, :, 2]
    origin = RADIUS * axis + np.array([0, 0, HEIGHT])
    # 10 mm recess terminates 40 mm from the flange. Include adverse 0.15 mm
    # axial end float and the projected Ø5 arbor tip radius at nonzero tilt.
    floor = np.einsum(
        "ij,ij->i", origin - 18.15 * axis - g["x"] - 40 * z, z
    ) - 2.5 * np.linalg.norm(np.cross(z, axis), axis=1)
    _, zero = layout.frames(target(angle, seated=True, roll=0))
    rotation = np.degrees(
        np.arctan2(g["R"][:, :, 0] @ zero[:3, 1], g["R"][:, :, 0] @ zero[:3, 0])
    )
    phase = abs((rotation - roll + 90) % 180 - 90)
    extra = {}
    if root_wrench:
        wrench = g["flange_wrench_n_nmm"]
        extra["external_at_root"] = np.column_stack(
            (
                wrench[:, :3],
                (wrench[:, 3:] + np.cross(pose[:, :3, 3], wrench[:, :3])) / 1000,
            )
        )
    return dict(
        **extra,
        nose=g["nose"],
        free=g["free_nose_mm"],
        entry=g["free_capture_margin_mm"],
        floor=floor,
        lateral=g["lateral_mm"],
        tilt=g["tilt_deg"],
        phase=phase,
        combined=g["lateral_mm"] + 2.5 * np.deg2rad(phase),
        effort=np.abs(drive - g["external_joint_nm"]).max(axis=1),
        radial=np.linalg.norm(g["radial_n"], axis=1),
        external=g["external_joint_nm"],
        x=g["x"],
        R=g["R"],
    )


def summarize(g, sl, mode, roll_change):
    d = {k: v[sl] for k, v in g.items()}
    near = d["nose"] >= -20
    entry = np.abs(d["free"] - ENTRY) <= 0.30
    crossings = np.flatnonzero(np.diff(d["free"] >= ENTRY))
    entry[crossings] = entry[crossings + 1] = True

    def extreme(key, mask, fn):
        return float(fn(d[key][mask])) if mask.any() else None

    row = dict(
        inlet_margin_mm=extreme("entry", entry, min),
        floor_margin_mm=extreme("floor", near, min),
        lateral_mm=extreme("lateral", near, max),
        tilt_deg=extreme("tilt", near, max),
        flat_deg=extreme("phase", near, max) if mode != "turn" else None,
        combined_mm=extreme("combined", near, max) if mode != "turn" else None,
        peak_drive_nm=float(max(d["effort"])),
        peak_guide_force_n=float(max(d["radial"])),
        wrist_travel_deg=float(roll_change),
    )
    limits = {
        "inlet_margin_mm": (0, False),
        "floor_margin_mm": (0, False),
        "lateral_mm": (0.25, True),
        "tilt_deg": (0.25, True),
        "flat_deg": (2, True),
        "combined_mm": (0.28, True),
        "peak_drive_nm": (28, True),
    }
    row["violations"] = [
        k
        for k, (bound, upper) in limits.items()
        if row[k] is not None and (row[k] > bound if upper else row[k] < bound)
    ]
    return row


def run():
    path = FOLDER / "signed-bead/result.json"
    r = json.loads(path.read_bytes())
    layout = CandidateLayout.read(FOLDER / "layout.json")
    if not r["passed"] or r["installation_evidence"]["assembly"] != layout.identity:
        raise ValueError("signed CHD episode required")
    parts = {p: matrix(OUT, p) for p in ("stator-carrier", "rotor-adapter")}
    source = ROOT / "generated/stiffness.json"
    fe = json.loads(source.read_bytes())
    if any(
        digest(ROOT / "generated" / (p + ".step")) != v
        for p, v in fe["step_sha256"].items()
    ):
        raise ValueError("passive CAD has changed")
    parts.update({k: np.asarray(v[-1]["compliance"]) for k, v in fe["parts"].items()})
    stations = r["station_angles_deg"]
    xml, groups = candidate_scene(layout, stations)

    class Recorder(Twin):
        def build_scene(self, _layout):
            return xml, groups

        def screen(self, d, static):
            states.append((d.qpos.copy(), d.qvel.copy()))

    twin = Recorder(layout)
    effort = Effort(twin.model, xml)
    stiffness = layout.mount_properties["simulated_motor"]["gear_nm_rad"]
    start = np.zeros(layout.axes)
    bursts = iter(r["motion_bursts"])
    results = []
    matches = total = 0
    for op in r["arm_moves"]:
        states = []
        assert op["state"] == "completed" and op["lease"]
        end = twin.move(start, op["target"], sensor_tracking=True)
        start = np.rad2deg(end.qpos)
        states = np.array(states)
        total += len(states)
        mode, _, knob = op["phase"].partition(" ")
        if mode not in ("insert", "turn", "withdraw"):
            continue
        if mode == "turn":
            burst = next(bursts)
            assert burst["knob"] == knob
            for f in burst["observations"]:
                assert (
                    abs(np.rad2deg(states[f["wrist_sample"], 0, -1]) - f["wrist_deg"])
                    < 1e-7
                )
                matches += 1
        # Sample the moving stroke by traveled joint displacement, including both ends.
        q, v = states[:, 0], states[:, 1]
        axis = np.argmax(np.ptp(q, axis=0))
        fractions = (q[:, axis] - q[0, axis]) / (q[-1, axis] - q[0, axis])
        triggers = np.unique(
            [
                np.argmin(abs(fractions - f))
                for f in (0.01, 0.05, 0.15, 0.25, 0.5, 0.75, 0.85, 0.95, 0.99)
            ]
        )
        roll = float(np.rad2deg(q[0, -1]))
        sign = int(np.sign(q[-1, -1] - q[0, -1]))
        blocks = []
        meta = []
        offset = 0
        for i in triggers:
            for rate in (60, 120, 180):
                for delay in (0, 20, 80):
                    p, s, a = delayed_stop(q[i], v[i], delay, rate)
                    blocks.append(np.stack((p, s, a), axis=1))
                    meta.append((slice(offset, offset + len(p)), int(i), rate, delay))
                    offset += len(p)
        pos, vel, acc = np.concatenate(blocks).transpose(1, 0, 2)
        drive, output = effort.evaluate(pos, vel, acc)
        for model, delta in (
            ("ideal-output", np.zeros_like(pos)),
            ("uncompensated-output", output / stiffness),
        ):
            g = measure(
                layout, stations[knob], knob, mode, roll, sign, pos, drive, delta, parts
            )
            for sl, i, rate, delay in meta:
                row = summarize(
                    g, sl, mode, np.rad2deg(pos[sl][-1, -1] - pos[sl][0, -1])
                )
                results.append(
                    dict(
                        operation=op["operation_id"],
                        phase=op["phase"],
                        trigger=i,
                        fraction=float(fractions[i]),
                        rate_deg_s2=rate,
                        delay_ms=delay,
                        model=model,
                        **row,
                    )
                )
    assert (
        total + 1 == r["screened_states"]
        and matches == sum(len(b["observations"]) for b in r["motion_bursts"])
        and next(bursts, None) is None
    )
    DEST.mkdir(exist_ok=True)
    report = dict(
        assembly=layout.identity,
        episode=digest(path),
        profile=digest(FOLDER / "profile.json"),
        passive_fea=digest(source),
        ticks=total,
        wrist_matches=matches,
        records=results,
    )
    (DEST / "cases.json").write_text(
        json.dumps(report, separators=(",", ":"), allow_nan=False) + "\n"
    )
    print("completed", len(results), "cases", flush=True)


if __name__ == "__main__":
    run()
