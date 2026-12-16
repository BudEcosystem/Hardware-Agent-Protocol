"""Reconstruct the signed arm-on-bench wrench during the four-knob inspection."""

import json
from xml.etree import ElementTree as ET

import mujoco
import numpy as np
from scipy.spatial.transform import Rotation

from joint_mount_chd_clamped_microscope import (
    CASE,
    INSTALLATION,
    LAYOUT,
    OUT,
    acceptance,
    setup,
)
from joint_mount_chd_loop_verify import CandidateLayout, candidate_scene, read
from joint_mount_chd_foundation_dynamics import RootDynamics, GuideLoads
from joint_mount_chd_bearing_gravity import BearingRegistration
from joint_mount_chd_reversal_sweep import insertion_state
from joint_mount_chd_engaged_stop import delayed_stop
from joint_mount_chd_reference_audit import transport
from joint_mount_chd_reference_replay import output_angles
from joint_mount_guide_contact import Guide, solve
from pickup_dimensions import HEIGHT, RADIUS
from pickup_guide_geometry import ENTRY
from twin import DT, Twin

RUN = OUT / "paired-light"
DATA = RUN / CASE
DEST = OUT / "bench-motion"


def floor_rotation(gravity):
    down = np.array([0.0, 0.0, -1.0])
    g = np.array(gravity, dtype=float)
    if g.shape != (3,) or not np.all(np.isfinite(g)) or np.linalg.norm(g) == 0:
        raise ValueError("expected finite nonzero gravity")
    g /= np.linalg.norm(g)
    axis = np.cross(g, down)
    size = np.linalg.norm(axis)
    if size < 1e-14:
        return (
            Rotation.identity() if g @ down > 0 else Rotation.from_rotvec([np.pi, 0, 0])
        )
    return Rotation.from_rotvec(axis * np.arctan2(size, g @ down) / size)


class InstalledDynamics(RootDynamics):
    def __init__(self, xml, gravity):
        tree = ET.fromstring(xml)
        node = tree.find("./worldbody/body[@name='joint0']")
        node.insert(0, ET.Element("freejoint", name="root-wrench-probe"))
        self.model = mujoco.MjModel.from_xml_string(
            ET.tostring(tree, encoding="unicode")
        )
        self.model.opt.gravity[:] = gravity
        assert self.model.body("joint0").id == 1 and self.model.nv == 10
        self.data = mujoco.MjData(self.model)
        self.momentum_data = mujoco.MjData(self.model)
        self.weight = self.model.body_subtreemass[1] * np.asarray(gravity)
        self.mouth = self.model.geom("tool-mouth").id
        self.arbors = {
            s: self.model.geom(s + "-arbor").id
            for s in ("focus", "stage_x", "stage_y", "light")
        }

    def trace(self, q, v, a, *, check_guides):
        n = len(q)
        body, static = np.empty((2, n, 6))
        flange, axis = np.empty((2, n, 3))
        nearby = (
            {s: np.zeros(n, dtype=bool) for s in self.arbors} if check_guides else {}
        )
        for i in range(n):
            body[i], static[i], flange[i], axis[i] = self.sample(q[i], v[i], a[i])
            for s, mask in nearby.items():
                mask[i] = (
                    mujoco.mj_geomDistance(
                        self.model, self.data, self.mouth, self.arbors[s], 0.0191, None
                    )
                    <= 0.019
                )
        return body, static, flange, axis, nearby


def velocities(q, initial):
    # The workcell's reversal follower uses this same one-tick angular velocity.
    # Acceleration is the change in that load-side velocity over a 2 ms tick.
    v = np.diff(q, axis=0, prepend=initial[None, :]) / DT
    return v, np.diff(v, axis=0, prepend=np.zeros((1, 4))) / DT


def triggers(q, v):
    speeds = np.max(abs(v), axis=1)
    if speeds.max() < np.radians(0.1):
        return []
    arclength = np.r_[0.0, np.cumsum(np.abs(np.diff(q, axis=0)).sum(axis=1))]
    return sorted(
        {
            int(speeds.argmax()),
            *(
                int(np.abs(arclength - frac * arclength[-1]).argmin())
                for frac in (0.25, 0.50, 0.75)
            ),
        }
    )


class ContactReplay:
    def __init__(self, layout, stations, mech):
        self.layout = layout
        self.loads = GuideLoads(layout, stations, [])
        self.bearing = np.array(mech["bearing_gravity"]["stiffness_nm_rad"])
        self.loads.registration = BearingRegistration(
            layout, self.loads.mount, self.bearing
        )
        self.mechanics = mech
        self.records = iter(mech["contacts"])
        self.count = 0
        self.max_difference = 0.0

    def signed(self, q, flags, phase):
        total = np.zeros((len(q), 6))
        for name, mask in flags.items():
            ids = np.flatnonzero(mask)
            if not len(ids):
                continue
            axis, pose, C, J = insertion_state(
                self.layout, self.loads, name, q[ids], self.bearing
            )
            keep = (pose[:, :3, 3] + 50 * pose[:, :3, 2]) @ axis - RADIUS >= ENTRY - 1
            ids = ids[keep]
            if not len(ids):
                continue
            pose, C, J = (w[keep] for w in (pose, C, J))
            observed = next(self.records)
            assert observed["station"] == name and observed["guide_samples"] == len(ids)
            flats = observed["flats_checked"]
            travel = (pose[-1, :3, 3] - pose[0, :3, 3]) @ axis
            slide = int(np.sign(travel)) if flats and abs(travel) > 1e-5 else 0
            spin = 0 if flats else int(np.sign(q[ids[-1], -1] - q[ids[0], -1]))
            comp = {
                "focus": self.mechanics["focus_guide_compliance_yz_mm_n"],
                "light": (0.01, 0, 0.01),
            }.get(name)
            guide = Guide(
                stiffness_n_mm=100,
                friction=0.30,
                radial_gap_mm=0.06,
                center_yz_mm=(0.05, 0),
                compliance_yz_mm_n=comp,
            )
            load = (
                self.mechanics["focus_local_process_force_n"]
                if name == "focus"
                else [10, 1, 0]
            )
            g = solve(
                pose,
                C,
                J,
                np.zeros((len(ids), 4)),
                axis,
                load,
                0.004,
                guide,
                slide=slide,
                spin=spin,
                nonlinear_reference_gear=False,
            )
            for key, val in [
                ("peak_radial_n", np.linalg.norm(g["radial_n"], axis=1).max()),
                ("peak_axial_drag_n", np.max(abs(g["axial_n"]))),
                ("peak_drag_nm", np.max(abs(g["drag_nmm"])) / 1000),
            ]:
                err = abs(val - observed[key])
                assert err < 1e-6, (phase, name, key, err)
                self.max_difference = max(self.max_difference, float(err))
            load = g["flange_wrench_n_nmm"]
            total[ids, :3] += load[:, :3]
            total[ids, 3:] += (
                load[:, 3:] + np.cross(pose[:, :3, 3], load[:, :3])
            ) / 1000
            self.count += 1
        return total


def run():
    from joint_mount_chd_workcell_mount_trial import acceptance as bench

    live, mech = read(DATA / "result.json"), read(DATA / "mechanics.json")
    spec, verified = read(RUN / "installation.json"), read(RUN / "verification.json")
    assert spec["state"] == "acquired" and verified["outcome"] == "done"
    assert spec["capture"]["files"] == bench.capture_files(DATA, 2)
    mount = setup(True)
    token = INSTALLATION.set(mount)
    DEST.mkdir(parents=True, exist_ok=True)
    try:
        layout = CandidateLayout.read(LAYOUT)
        xml, geoms = candidate_scene(layout, live["station_angles_deg"])
        assert (
            mount.built_scenes["workcell"] == spec["mount"]["built_scenes"]["workcell"]
        )
        root = InstalledDynamics(xml, mount.gravity)
        rotation = floor_rotation(mount.gravity)

        def wrench(w):
            return np.column_stack([rotation.apply(w[:, :3]), rotation.apply(w[:, 3:])])

        class Recorder(Twin):
            def build_scene(self, layout):
                return xml, geoms

            def screen(self, d, static):
                pass

        plant = Recorder(layout)
        plant.model.opt.gravity[:] = mount.gravity
        plant.reference_transport, recorded = transport(DATA)
        contacts = ContactReplay(layout, live["station_angles_deg"], mech)
        history = mech["reversal"]
        half = np.asarray(history["full_width_arcmin"]) / 120 + np.zeros(4)
        datum = half * np.array(history["home_flank"])
        previous = np.zeros(4)
        chunks = []
        records = []
        ticks = 0
        matched = 0
        bursts = iter(live["motion_bursts"])
        error = np.zeros(6)

        def store(kind, q, v, a, body, static, flange, axis, tool, meta):
            nonlocal ticks
            records.append(
                dict(mode=kind, model=kind, offset=ticks, samples=len(q), **meta)
            )
            ticks += len(q)
            chunks.append(
                (
                    q,
                    v,
                    a,
                    wrench(body),
                    wrench(static),
                    rotation.apply(flange),
                    rotation.apply(axis),
                    wrench(tool),
                )
            )

        for op, (move, h) in enumerate(
            zip(live["arm_moves"], history["history"], strict=True)
        ):
            assert (
                h["accepted"]
                and move["state"] == "completed"
                and move["lease"]
                and h["operation_id"] == move["operation_id"]
            )
            outputs = []
            for k, seg in enumerate(h["segments"]):
                trace = []
                plant.move(
                    seg["initial_upstream_deg"],
                    seg["target_upstream_deg"],
                    samples=trace,
                    sensor_tracking=True,
                )
                upstream = np.array([x[0] for x in trace])
                output = output_angles(upstream, previous, datum, half)
                assert len(output) == seg["samples"]
                np.testing.assert_allclose(
                    output[-1], seg["output_deg"], atol=1e-7, rtol=0
                )
                q = np.radians(output)
                v, a = velocities(q, np.radians(previous))
                previous = output[-1]
                outputs.append(output)
                body, static, flange, axis, mask = root.trace(
                    q, v, a, check_guides=True
                )
                tool = contacts.signed(q, mask, move["phase"])
                meta = dict(
                    operation_index=op,
                    operation_id=h["operation_id"],
                    phase=move["phase"],
                    segment=k,
                    segment_kind=seg["kind"],
                )
                store("inspection", q, v, a, body, static, flange, axis, tool, meta)
                idx = int(np.linalg.norm(body[:, :3] - static[:, :3], axis=1).argmax())
                error = np.maximum(error, root.check(q[idx], v[idx], a[idx]))
                for i in triggers(q, v):
                    for delay in (0, 20, 80):
                        qp, vp, ap = delayed_stop(q[i], v[i], delay, 180)
                        bp, sp, fp, zp, _ = root.trace(qp, vp, ap, check_guides=False)
                        store(
                            f"stop-{delay}",
                            qp,
                            vp,
                            ap,
                            bp,
                            sp,
                            fp,
                            zp,
                            np.zeros_like(bp),
                            dict(trigger_tick=i, **meta),
                        )
            if move["phase"].startswith("turn "):
                b = next(bursts)
                assert b["knob"] == move["phase"].split()[1]
                pos = np.concatenate(outputs)
                for shot in b["observations"]:
                    np.testing.assert_allclose(
                        pos[shot["wrist_sample"], -1],
                        shot["wrist_deg"],
                        atol=1e-7,
                        rtol=0,
                    )
                    matched += 1
        assert (
            matched == verified["steps"]["moving_frames"] and next(bursts, None) is None
        )
        assert (
            plant.reference_transport.segments == recorded
            and next(contacts.records, None) is None
        )
        assert (
            sum(r["samples"] for r in records if r["mode"] == "inspection")
            == verified["clearance"]["reconstructed_poses"]
        )
        assert error.max() < 1e-5, error
        fields = ["q", "v", "a", "body", "static", "flange", "axis", "tool"]
        np.savez_compressed(
            DEST / "traces.npz",
            **dict(zip(fields, map(np.concatenate, zip(*chunks)), strict=True)),
        )
        acceptance.save(
            DEST / "records.json",
            dict(
                segments=records,
                dt_s=DT,
                contacts=contacts.count,
                contact_max_numeric_discrepancy=contacts.max_difference,
                moving_shutters=matched,
                gravity_root_m_s2=mount.gravity.tolist(),
                arm_mass_kg=float(np.linalg.norm(root.weight) / 9.81),
                momentum_check_max_abs=error.tolist(),
                sources={
                    p.name: acceptance.digest(p)
                    for p in (
                        DATA / "result.json",
                        DATA / "mechanics.json",
                        RUN / "verification.json",
                        RUN / "installation.json",
                        DEST / "traces.npz",
                    )
                },
            ),
        )
    finally:
        INSTALLATION.reset(token)


if __name__ == "__main__":
    run()
