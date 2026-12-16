"""Replay the mounted microscope episode and resolve arm loads at its three mounting planes."""

import json
from xml.etree import ElementTree as ET

import mujoco
import numpy as np

from joint_mount_chd_engaged_stop import delayed_stop
from joint_mount_chd_foundation_registration import HomeRegistration
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from joint_mount_chd_precision import matrix
from joint_mount_chd_trial import candidate_chain, candidate_scene, foundation_matrices
from joint_mount_guide_contact import Guide, solve
from kit import ROOT
from pickup_dimensions import HEIGHT, RADIUS
from pickup_guide_geometry import ENTRY
from pickup_rack import radial
from twin import DT, Twin, build

FOLDER = OUT / "foundation"
RUN = OUT / "simulation/13000/foundation-home"
GROUP = ("root-seam", "foot-anchors", "frame-bolts")


class RootDynamics:
    def __init__(self, layout):
        xml = ET.fromstring(build(layout)[0])
        first = xml.find("worldbody/body")
        first.insert(0, ET.Element("freejoint", name="bench-root"))
        self.model = mujoco.MjModel.from_xml_string(
            ET.tostring(xml, encoding="unicode")
        )
        self.data = mujoco.MjData(self.model)
        self.momentum_data = mujoco.MjData(self.model)
        assert np.array_equal(self.data.qpos[:7], [0, 0, 0, 1, 0, 0, 0])
        self.weight = self.model.body_subtreemass[1] * self.model.opt.gravity

    def sample(self, q, v, a):
        d = self.data
        d.qacc[:6] = 0
        d.qpos[7:], d.qvel[6:], d.qacc[6:] = q, v, a
        mujoco.mj_inverse(self.model, d)
        assert d.ncon == 0
        # Opposite of the world force/torque required to hold the virtual base fixed.
        load = -d.qfrc_inverse[:6].copy()
        static = np.r_[self.weight, np.cross(d.subtree_com[1], self.weight)]
        site = d.site("tcp")
        return load, static, site.xpos.copy(), site.xmat.reshape(3, 3)[:, 2].copy()

    def momentum(self, q, v):
        d = self.momentum_data
        d.qpos[7:], d.qvel[6:] = q, v
        mujoco.mj_forward(self.model, d)
        mujoco.mj_subtreeVel(self.model, d)
        linear = self.model.body_subtreemass[1] * d.subtree_linvel[1]
        return np.r_[linear, d.subtree_angmom[1] + np.cross(d.subtree_com[1], linear)]

    def check(self, q, v, a, h=0.00005):
        actual, gravity, *_ = self.sample(q, v, a)
        before = self.momentum(q - h * v + 0.5 * h * h * a, v - h * a)
        after = self.momentum(q + h * v + 0.5 * h * h * a, v + h * a)
        return np.abs(actual - (gravity - (after - before) / (2 * h)))


def groups():
    dims = json.loads((FOLDER / "fit.json").read_bytes())["dimensions"]
    foot = dims["foot_mass_kg"]
    mass = (0, foot, foot + dims["support_mass_kg"])
    z = (0, dims["foot_contact_z_mm"] / 1000, dims["frame_contact_z_mm"] / 1000)
    corners = np.array([[-1, -1], [-1, 1], [1, -1], [1, 1]]) * 0.04 / np.sqrt(2)
    xy = (
        corners,
        np.array(dims["foot_anchor_xy_mm"]) / 1000,
        np.array(dims["frame_bolt_xy_mm"]) / 1000,
    )
    cg = np.array(dims["foot_cg_mm"]) / 1000
    return [
        (
            points,
            height,
            np.r_[
                [0.0, 0.0, -kg * 9.81],
                np.cross(cg, [0, 0, -foot * 9.81]) if kg else np.zeros(3),
            ],
        )
        for points, height, kg in zip(xy, z, mass, strict=True)
    ]


def reactions(pattern, w):
    xy, z, extra = pattern
    force = w[:, :3] + extra[:3]
    moment = w[:, 3:] + extra[3:] - np.cross([0, 0, z], force)
    x, y = xy.T
    axial_map = np.linalg.pinv(np.array([np.ones(len(x)), y, -x]))
    axial = np.column_stack([force[:, 2], moment[:, :2]]) @ axial_map.T
    tangential = np.column_stack([-y, x]) / np.sum(x * x + y * y)
    lateral = (
        force[:, None, :2] / len(x) + moment[:, 2, None, None] * tangential[None, :, :]
    )
    # All six reactions must equilibrate separately at this plane.
    carried = np.concatenate((lateral, axial[:, :, None]), axis=2)
    recovered = np.cross(np.column_stack([x, y, np.zeros(len(x))]), carried).sum(1)
    if max(abs(carried.sum(1) - force).max(), abs(recovered - moment).max()) > 1e-9:
        raise ValueError("fastener group fails wrench closure")
    return axial, np.linalg.norm(lateral, axis=2)


class GuideLoads:
    def __init__(self, layout, stations, live):
        self.layout = layout
        self.stations = stations
        self.mount = foundation_matrices()
        self.registration = HomeRegistration(layout, self.mount)
        self.parts = {p: matrix(OUT, p) for p in ("stator-carrier", "rotor-adapter")}
        fe = json.loads((ROOT / "generated/stiffness.json").read_bytes())
        self.parts.update(
            {p: np.array(r[-1]["compliance"]) for p, r in fe["parts"].items()}
        )
        self.live = iter(live)
        self.minimum_stop_floor_mm = np.inf
        self.maximum_stop_lateral_mm = 0.0
        self.error = 0.0
        self.count = 0

    def evaluate(self, mode, knob, q, mask, spin, *, logged):
        load = np.zeros((len(q), 6))
        valid = np.flatnonzero(mask)
        if not len(valid):
            return load
        pose, C, J = candidate_chain(
            self.layout, q[valid], self.parts, foundation=self.mount
        )
        pose, C, J = self.registration.correct(q[valid], pose, C, J)
        axis = radial(self.stations[knob])
        near = (pose[:, :3, 3] + 50 * pose[:, :3, 2]) @ axis - RADIUS >= ENTRY - 1
        valid = valid[near]
        if not len(valid):
            return load
        pose, C, J = pose[near], C[near], J[near]
        slide = (
            int(np.sign((pose[-1, :3, 3] - pose[0, :3, 3]) @ axis))
            if mode != "turn"
            else 0
        )
        if not logged and mode in ("insert", "withdraw"):
            slide = 1 if mode == "insert" else -1
        g = solve(
            pose,
            C,
            J,
            np.zeros((len(valid), 4)),
            axis,
            [0, 10, 0] if knob == "focus" else [10, 1, 0],
            0.004,
            Guide(
                stiffness_n_mm=100,
                friction=0.30,
                radial_gap_mm=0.06,
                center_yz_mm=(0.05, 0),
            ),
            slide=slide,
            spin=spin if mode == "turn" else 0,
            nonlinear_reference_gear=False,
        )
        if not logged:
            z = g["R"][:, :, 2]
            origin = RADIUS * axis + [0, 0, HEIGHT]
            floor = np.einsum(
                "ij,ij->i", origin - 18.15 * axis - g["x"] - 40 * z, z
            ) - 2.5 * np.linalg.norm(np.cross(z, axis), axis=1)
            near_socket = g["nose"] >= -20
            if near_socket.any():
                self.minimum_stop_floor_mm = min(
                    self.minimum_stop_floor_mm, float(floor[near_socket].min())
                )
                self.maximum_stop_lateral_mm = max(
                    self.maximum_stop_lateral_mm,
                    float(g["lateral_mm"][near_socket].max()),
                )
                if floor[near_socket].min() <= 0:
                    raise ValueError(
                        "stop reconstruction reached the blind socket floor"
                    )
        w = g["flange_wrench_n_nmm"]
        load[valid, :3] = w[:, :3]
        load[valid, 3:] = (w[:, 3:] + np.cross(pose[:, :3, 3], w[:, :3])) / 1000
        if logged:
            record = next(self.live)
            assert record["station"] == knob and record["guide_samples"] == len(valid)
            error = abs(
                record["peak_radial_n"] - np.linalg.norm(g["radial_n"], axis=1).max()
            )
            self.error = max(self.error, error)
            assert error < 1e-5
            self.count += 1
        return load


class Campaign:
    def __init__(self, layout):
        self.root = RootDynamics(layout)
        self.groups = groups()
        self.records = []
        self.samples = []
        self.sample_count = 0
        self.check_error = np.zeros(6)

    def measure(self, label, phase, q, v, a, tool, case):
        loaded, static, flange, axis = map(
            np.asarray,
            zip(
                *(self.root.sample(*state) for state in zip(q, v, a, strict=True)),
                strict=True,
            ),
        )
        observed = loaded + tool
        row = dict(
            case=case,
            phase=phase,
            model=label,
            samples=len(q),
            offset=self.sample_count,
            peak_dynamic_force_n=float(
                np.linalg.norm((loaded - static)[:, :3], axis=1).max()
            ),
            peak_dynamic_moment_nm=float(
                np.linalg.norm((loaded - static)[:, 3:], axis=1).max()
            ),
            peaks={},
        )
        witnesses = set()
        for n, pattern in zip(GROUP, self.groups, strict=True):
            axial, shear = reactions(pattern, observed)
            gravity_axial, gravity_shear = reactions(pattern, static + tool)
            peaks = {}
            for key, values, ref in [
                ("uplift_n", axial, gravity_axial),
                ("compression_n", -axial, -gravity_axial),
                ("shear_n", shear, gravity_shear),
            ]:
                i, j = np.unravel_index(values.argmax(), values.shape)
                witnesses.add(int(i))
                peaks[key] = dict(
                    value=float(values[i, j]),
                    position=int(j),
                    tick=int(i),
                    same_pose_quasistatic=float(ref[i, j]),
                    peak_quasistatic=float(ref.max()),
                    max_absolute_dynamic_change=float(abs(values - ref).max()),
                )
            row["peaks"][n] = peaks
        # Keep full state and root wrench for each distinct limiting witness.
        row["witnesses"] = {}
        for i in sorted(witnesses):
            self.check_error = np.maximum(
                self.check_error, self.root.check(q[i], v[i], a[i])
            )
            row["witnesses"][i] = dict(
                q_rad=q[i].tolist(),
                v_rad_s=v[i].tolist(),
                a_rad_s2=a[i].tolist(),
                flange_m=flange[i].tolist(),
                flange_axis=axis[i].tolist(),
                process_and_guide=tool[i].tolist(),
                arm_weight_and_inertia=loaded[i].tolist(),
                total=observed[i].tolist(),
            )
        self.samples.append((q, v, a, tool, loaded, static, flange, axis))
        self.sample_count += len(q)
        self.records.append(row)


def run():
    layout = CandidateLayout.read(OUT / "simulation/13000/layout.json")
    episode = json.loads((RUN / "result.json").read_bytes())
    receipts = json.loads((RUN / "mechanics.json").read_bytes())
    if (
        not episode["passed"]
        or episode["assembly"] != layout.identity
        or receipts["support_elasticity_sha256"] != digest(FOLDER / "elasticity.json")
    ):
        raise ValueError("source support or arm differs")
    guide = GuideLoads(layout, episode["station_angles_deg"], receipts["contacts"])
    xml, geoms = candidate_scene(layout, episode["station_angles_deg"])
    campaign = Campaign(layout)

    class Recorder(Twin):
        def build_scene(self, layout):
            return xml, geoms

        def screen(self, d, static):
            states.append((d.qpos.copy(), d.qvel.copy(), d.qacc.copy()))
            if arbor is not None:
                masks.append(
                    mujoco.mj_geomDistance(self.model, d, mouth, arbor, 0.0191, None)
                    <= 0.019
                )

    twin = Recorder(layout)
    campaign_probe = mujoco.MjData(twin.model)
    mouth = twin.model.geom("tool-mouth").id
    shutters = iter(episode["motion_bursts"])
    matches = ticks = 0
    initial = np.zeros(layout.axes)
    for idx, op in enumerate(episode["arm_moves"]):
        assert op["lease"] and op["state"] == "completed"
        phase = op["phase"]
        mode, _, knob = phase.partition(" ")
        contact = mode in ("turn", "withdraw", "insert")
        arbor = twin.model.geom(knob + "-arbor").id if contact else None
        states, masks = [], []
        end = twin.move(initial, op["target"], sensor_tracking=True)
        initial = np.degrees(end.qpos)
        q, v, a = np.asarray(states).transpose(1, 0, 2)
        ticks += len(q)
        spin = int(np.sign(q[-1, -1] - q[0, -1]))
        if mode == "turn":
            burst = next(shutters)
            assert burst["knob"] == knob
            for shot in burst["observations"]:
                assert (
                    abs(np.degrees(q[shot["wrist_sample"], -1]) - shot["wrist_deg"])
                    < 1e-7
                )
                matches += 1
        tool = (
            guide.evaluate(mode, knob, q, masks, spin, logged=True)
            if contact
            else np.zeros((len(q), 6))
        )
        campaign.measure("recorded motion", phase, q, v, a, tool, dict(operation=idx))
        axis = int(np.argmax(np.ptp(q, axis=0)))
        if np.ptp(q[:, axis]) < 1e-9:
            picks = [0]
        else:
            frac = (q[:, axis] - q[0, axis]) / (q[-1, axis] - q[0, axis])
            picks = sorted(
                {
                    int(abs(v).max(axis=1).argmax()),
                    *(int(abs(frac - f).argmin()) for f in (0.25, 0.50, 0.75)),
                }
            )
        for trigger in picks:
            for delay in (0, 80):
                pos, vel, acc = delayed_stop(q[trigger], v[trigger], delay, 180)
                if contact:
                    mask = []
                    for p in pos:
                        d = campaign_probe
                        d.qpos[:] = p
                        mujoco.mj_kinematics(twin.model, d)
                        mask.append(
                            mujoco.mj_geomDistance(
                                twin.model, d, mouth, arbor, 0.0191, None
                            )
                            <= 0.019
                        )
                    tool = guide.evaluate(mode, knob, pos, mask, spin, logged=False)
                else:
                    tool = np.zeros((len(pos), 6))
                campaign.measure(
                    "powered stop",
                    phase,
                    pos,
                    vel,
                    acc,
                    tool,
                    dict(operation=idx, trigger=trigger, delay_ms=delay),
                )
        print(idx, phase, len(q), flush=True)
    assert (
        ticks + 1 == episode["screened_states"]
        and matches == 184
        and next(shutters, None) is None
    )
    assert guide.count == len(receipts["contacts"]) and next(guide.live, None) is None
    assert campaign.check_error.max() < 2e-5
    summary = {}
    for label in ("recorded motion", "powered stop"):
        selected = [r for r in campaign.records if r["model"] == label]
        group_peaks = {}
        for n in GROUP:
            group_peaks[n] = {}
            for k in ("uplift_n", "compression_n", "shear_n"):
                best = max(selected, key=lambda r: r["peaks"][n][k]["value"])
                group_peaks[n][k] = dict(
                    phase=best["phase"],
                    **best["case"],
                    **best["peaks"][n][k],
                    max_quasistatic_all_cases=max(
                        r["peaks"][n][k]["peak_quasistatic"] for r in selected
                    ),
                    max_absolute_dynamic_change_all_cases=max(
                        r["peaks"][n][k]["max_absolute_dynamic_change"]
                        for r in selected
                    ),
                )
        summary[label] = dict(
            cases=len(selected),
            ticks=sum(r["samples"] for r in selected),
            groups=group_peaks,
            peak_dynamic_force_n=max(r["peak_dynamic_force_n"] for r in selected),
            peak_dynamic_moment_nm=max(r["peak_dynamic_moment_nm"] for r in selected),
        )
    sample_path = FOLDER / "motion-load-traces.npz"
    fields = (
        "q_rad",
        "v_rad_s",
        "a_rad_s2",
        "external_at_root",
        "body_reaction",
        "gravity",
        "flange_m",
        "tool_axis",
    )
    np.savez_compressed(
        sample_path,
        **{
            k: np.concatenate(v)
            for k, v in zip(fields, zip(*campaign.samples, strict=True), strict=True)
        },
    )
    report = dict(
        trace_sha256=digest(sample_path),
        min_engaged_stop_floor_margin_mm=guide.minimum_stop_floor_mm,
        max_engaged_stop_lateral_mm=guide.maximum_stop_lateral_mm,
        assembly=layout.identity,
        episode_sha256=digest(RUN / "result.json"),
        mechanics_sha256=digest(RUN / "mechanics.json"),
        fit_sha256=digest(FOLDER / "fit.json"),
        elasticity_sha256=digest(FOLDER / "elasticity.json"),
        step_s=DT,
        checked_contacts=guide.count,
        radial_receipt_max_error_n=guide.error,
        matched_shutters=matches,
        momentum_derivative_max_error_force_n=campaign.check_error[:3].max(),
        momentum_derivative_max_error_moment_nm=campaign.check_error[3:].max(),
        summary=summary,
        records=campaign.records,
    )
    (FOLDER / "dynamic-reactions.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    print({k: r["groups"]["frame-bolts"]["shear_n"] for k, r in summary.items()})


if __name__ == "__main__":
    run()
