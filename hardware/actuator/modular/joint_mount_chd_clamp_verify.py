"""Replay the clamp-equipped arm and bound clearance between reconstructed load-side poses."""

from datetime import datetime

import mujoco
import numpy as np
from joint_mount_chd_recorded_source import recorded_source
from joint_mount_chd_clamped_microscope import (
    CASE,
    GEOMETRY,
    INSTALLATION,
    LAYOUT,
    OUT,
    PROVENANCE,
    WiredLayout,
    acceptance,
    pairs_for,
    setup,
)
from joint_mount_chd_loop_verify import (
    CandidateLayout,
    REPLAY_MODEL_DIGEST,
    candidate_scene,
    check,
    counterfactual,
    installation,
    native_witness,
    rate_enrollment,
    read,
    receipt,
    verify_field,
    verify_index,
    verify_steps,
)
from joint_mount_chd_bearing_gravity import BearingRegistration
from joint_mount_chd_trial import foundation_matrices
from twin import CLEARANCE_M


class RouteClearance:
    def __init__(self, model):
        self.model = model
        self.data = mujoco.MjData(model)
        self.a, self.b = pairs_for(model).T
        self.radii = model.geom_rbound[self.a] + model.geom_rbound[self.b]
        self.radii[
            (model.geom_type[self.a] == mujoco.mjtGeom.mjGEOM_PLANE)
            | (model.geom_type[self.b] == mujoco.mjtGeom.mjGEOM_PLANE)
        ] = np.inf
        # Sum actual parent offsets and local enclosing radius from each moving
        # geometry to each ancestor hinge. This bounds reach at every joint angle.
        reach = 0.0
        for i in set(self.a) | set(self.b):
            body = model.geom_bodyid[i]
            distance = np.linalg.norm(model.geom_pos[i]) + model.geom_rbound[i]
            while body:
                if model.body_jntnum[body]:
                    joint = model.body_jntadr[body]
                    assert (
                        model.body_jntnum[body] == 1
                        and model.jnt_type[joint] == mujoco.mjtJoint.mjJNT_HINGE
                    )
                    reach = max(reach, distance + np.linalg.norm(model.jnt_pos[joint]))
                distance += np.linalg.norm(model.body_pos[body])
                body = model.body_parentid[body]
        self.reach = float(reach)
        self.minimum = self.lower = 0.1
        self.steps = self.evaluations = 0
        self.last = np.zeros(4)
        self.witness = None

    def gap(self, q, phase):
        self.data.qpos[:] = q
        mujoco.mj_kinematics(self.model, self.data)
        xyz = self.data.geom_xpos
        delta = xyz[self.a] - xyz[self.b]
        near = np.linalg.norm(delta, axis=1) <= self.radii + 0.100001
        distances = [
            (
                mujoco.mj_geomDistance(
                    self.model, self.data, int(a), int(b), 0.1, None
                ),
                a,
                b,
            )
            for a, b in zip(self.a[near], self.b[near])
        ]
        gap, a, b = min(distances)
        if gap < self.minimum:
            self.minimum = gap
            self.witness = dict(
                phase=phase,
                pose_deg=np.degrees(q).tolist(),
                pair=[self.model.geom(int(i)).name for i in (a, b)],
            )
        self.evaluations += 1
        return gap

    def observe(self, move, positions):
        q = np.vstack([self.last, np.radians(positions)])
        self.last = q[-1].copy()
        self.steps += len(positions)
        arc = np.r_[0.0, np.cumsum(np.abs(np.diff(q, axis=0)).sum(axis=1))]
        phase = move["phase"]
        cache = {}

        def endpoint(i):
            if i not in cache:
                cache[i] = self.gap(q[i], phase)
            return cache[i]

        def interval(i, j):
            distance = arc[j] - arc[i]
            # Each point is within half the interval's arc length of an
            # endpoint. Both geometries can move at up to reach * angular rate.
            bound = min(endpoint(i), endpoint(j)) - self.reach * distance
            if bound >= CLEARANCE_M:
                self.lower = min(self.lower, bound)
                return
            if j == i + 1:
                raise ValueError(
                    f"Uncertified {phase} clearance {bound} m at {q[i]}..{q[j]}"
                )
            mid = np.searchsorted(arc, (arc[i] + arc[j]) / 2)
            mid = min(j - 1, max(i + 1, mid))
            interval(i, mid)
            interval(mid, j)

        interval(0, len(q) - 1)

    def result(self):
        return dict(
            minimum_sampled_mm=self.minimum * 1000,
            lower_bound_mm=self.lower * 1000,
            requirement_mm=CLEARANCE_M * 1000,
            witness=self.witness,
            evaluated_poses=self.evaluations,
            reconstructed_poses=self.steps,
            link_radius_bound_m=self.reach,
            pairs=len(self.a),
        )


def run(case="microscope"):
    path = OUT / case
    spec = read(path / "installation.json")
    assert spec["state"] == "acquired" and spec["case"] == CASE
    cap = spec["capture"]
    folder = path / CASE
    assert cap["files"] == acceptance.capture_files(folder, 2)
    model_id = spec["model_sha256"]
    assert model_id == acceptance.CHECKPOINT
    sources = {p.name: p for p in [*PROVENANCE, GEOMETRY, OUT / "clamp.step"]}
    paired = case == "paired-light"
    if not paired:
        del (
            sources["joint_mount_socket_trial.py"],
            sources["joint_mount_guide_contact.py"],
        )
        sources["joint_mount_chd_clamped_microscope.py"] = (
            OUT / "original-acquisition.py"
        )
    assert spec["sources"] == {
        n: acceptance.digest(recorded_source(path, p, n)) for n, p in sources.items()
    }
    assert bool(spec["mount"].get("paired_light")) == paired
    assert spec["base_cable_identity"] == WiredLayout.read(LAYOUT).identity
    live = read(folder / "result.json")
    profile = read(folder / "site-profile.json")
    assert (
        profile["result_sha256"] == acceptance.digest(folder / "result.json")
        and profile["checkpoint"] == model_id
    )
    t0, t1 = (datetime.fromisoformat(spec[k]) for k in ("started_at", "ended_at"))
    ids = set()
    for reply in live["trace"]:
        item = receipt(reply["reply"])
        assert (
            item["resolved_models"] == [live["model"]]
            and item["result_id"] == reply["result_id"]
        )
        assert (
            t0 <= datetime.fromisoformat(reply["reply"]["created_at"]) <= t1
            and item["result_id"] not in ids
        )
        ids.add(item["result_id"])
    assert ids
    layout = CandidateLayout.read(LAYOUT)
    assert live["assembly"] == layout.identity
    mount = setup(paired)
    token = INSTALLATION.set(mount)
    replay = REPLAY_MODEL_DIGEST.set(model_id)
    try:
        reg = BearingRegistration(layout, foundation_matrices(), 125000)
        xml, _ = candidate_scene(layout, live["station_angles_deg"])
        model = mujoco.MjModel.from_xml_string(xml)
        model.opt.gravity[:] = mount.gravity
        recorded = spec["mount"]
        assert (
            mount.built_scenes == recorded["built_scenes"]
            and len(mount.built_scenes) == 2
        )
        for built in (model, reg.model):
            masses = [built.body(f"power-clamp-{j}").mass.item() for j in range(1, 5)]
            np.testing.assert_allclose(
                masses, read(GEOMETRY)["mass_kg"], atol=1e-12, rtol=0
            )
        peak = recorded["peak"]
        demand, _ = native_witness(model, peak["pose_deg"], peak["contact_mm"])
        np.testing.assert_allclose(
            demand[peak["joint"] - 1], peak["nm"], atol=1e-8, rtol=0
        )
        route = RouteClearance(model)
        assert len(route.a) == recorded["clamp_pairs"]
        enrolled, pin = rate_enrollment(CASE)
        task = read(enrolled)["cases"][CASE]
        assert cap["enrollment"] == pin
        moves = live["arm_moves"]
        done = live["answer"]["outcome"] == "done"
        light_segments = []

        def observe(move, q):
            route.observe(move, q)
            if move["phase"] == "insert light":
                light_segments.append(q)

        with installation(CASE, task):
            assert verify_field(folder)["released"]
            check(
                CASE,
                root=path,
                layout_path=LAYOUT,
                fixed_route=False,
                gravity_m_s2=mount.gravity,
                drive_duty=done,
                per_operation_duty=done,
                observe_positions=observe,
            )
            images = counterfactual(folder, task, live)
            if done:
                verify_index(folder, live, task)
        assert images["max_shifted_rms_dn"] < 1.2
        audit = read(folder / "audit.json")
        report = dict(
            outcome=live["answer"]["outcome"],
            operations=len(moves),
            last_phase=moves[-1]["phase"],
            replies=len(ids),
            model=live["model"],
            source_frames=images["shutters"],
            peak_holding_nm=peak["nm"],
            peak_joint=peak["joint"],
            pose_deg=peak["pose_deg"],
            peak_loaded_socket_error_mm=audit["max_loaded_socket_error_mm"],
            per_clamp_kg=masses[0],
            clearance=route.result(),
        )
        if done:
            assert (
                live["passed"]
                and not live["fault"]
                and not recorded["refusal"]
                and moves[-1]["phase"] == "park"
            )
            assert all(m["lease"] and m["state"] == "completed" for m in moves)
            report.update(
                steps=verify_steps(folder, live, require_anchor=True),
                field_error_um=live["specimen_check"]["error_um"],
            )
        else:
            assert moves[-1]["state"] == "failed" and moves[-1]["effect"] == "none"
            report["refusal"] = moves[-1]["error"]["message"]
        if light_segments:
            report["illumination_contact"] = inspect_guide(
                layout, live, folder, light_segments[-1], paired
            )
        acceptance.save(path / "verification.json", report)
    finally:
        REPLAY_MODEL_DIGEST.reset(replay)
        INSTALLATION.reset(token)


def inspect_guide(layout, live, folder, positions, paired):
    from joint_mount_chd_foundation_dynamics import GuideLoads
    from joint_mount_chd_reversal_sweep import insertion_state, screen_insertion

    mechanics = read(folder / "mechanics.json")
    stiffness = np.asarray(mechanics["bearing_gravity"]["stiffness_nm_rad"])
    loads = GuideLoads(layout, live["station_angles_deg"], [])
    loads.registration = BearingRegistration(layout, loads.mount, stiffness)
    q = np.radians(positions)
    state = insertion_state(layout, loads, "light", q, stiffness)
    single = screen_insertion("light", q, *state)
    dual = screen_insertion("light", q, *state, guide_compliance=(0.01, 0, 0.01))
    assert dual["radial_and_tilt_pass"] and dual["max_residual_n"] < 2e-7
    if not paired:
        assert single.get("unresolved") == live["arm_moves"][-1]["error"]["message"]
    return dict(one_contact=single, two_contacts=dual)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "case", choices=["microscope", "paired-light"], nargs="?", default="microscope"
    )
    run(parser.parse_args().case)
