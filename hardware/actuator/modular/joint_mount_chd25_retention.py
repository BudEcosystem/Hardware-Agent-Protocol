"""Evaluate static output-shaft holding on sampled poses from the packaged six-axis missions."""

import csv
from hashlib import sha256
import json
import sys
from pathlib import Path

import mujoco
import numpy as np

from joint_mount_chd25_can_span_loads import can_first_moment
from joint_mount_chd25_can_spans import DATA, WORK, LAYOUT
from joint_mount_chd25_fillet_loads import first_moment, G
from workcell.microscope_acceptance.acceptance import sources

POST = WORK.parents[3]
RESULTS = POST / "runtime-qualification"
DEST = POST / "chd-25/output-retention"
FORCE = 10.0
COUPLES = (0.0, 0.25, 1.0)


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def harness_inputs():
    return (
        read(DATA / "installed-selection.json")["rows"],
        read(WORK / "full-span-design.json")["rows"],
        read(WORK / "grip-replay.json"),
        read(WORK / "grip-mass.json"),
    )


def campaign(inputs):
    from joint_mount_chd25_four_knob_review import rounded_evidence

    rows = []
    cases = {}
    dc, can, mounts, _ = inputs
    placement = [
        {k: p[k] for k in ("joint", "clock_deg", "shift_z_mm")}
        for p in mounts["placements"]
    ]
    for case in read(RESULTS / "qualification.json")["cases"]:
        folder = RESULTS / case["case"]
        path = folder / "mission.json"
        mission = read(path)
        assert digest(path) == case["mission_sha256"] and case["benchmark_pass"]
        checked = rounded_evidence(mission)
        schedule = mission["rounded_harness"]["schedule"]
        assert (
            schedule["rows"],
            schedule["can_harness"]["rows"],
            schedule["can_harness"]["placements"],
        ) == (dc, can, placement)
        motions = mission["rounded_harness"]["motions"]
        start = len(rows)
        for move_index, (move, motion) in enumerate(
            zip(mission["moves"], motions, strict=True)
        ):
            source = (case["case"], move_index + 1, move["label"], move["station"])
            for i, sample in enumerate(motion["geometry_samples"]):
                rows.append((sample["pose_deg"], (*source, str(i))))
            rows.append((move["settled_deg"], (*source, "settled")))
        cases[case["case"]] = dict(
            mission_sha256=digest(path),
            installed_layout=checked["assembly"],
            moves=len(motions),
            geometry_samples=len(rows) - start - len(motions),
        )
    poses, first = np.unique([pose for pose, _ in rows], axis=0, return_index=True)
    return poses, [rows[i][1] for i in first], cases


def harness_moment(poses, subdivisions, inputs):
    dc, can, mounts, stock = inputs
    return first_moment(dc, poses, subdivisions)[0] + can_first_moment(
        poses, subdivisions, can, mounts, stock
    )


def harness_gravity_gradient(poses, inputs, subdivisions, step_deg):
    # d(sum mass * position)/dq has units of kg m/rad in the installation basis.
    vectors = []
    for dq in np.eye(6) * step_deg:
        plus = harness_moment(poses + dq, subdivisions, inputs)
        minus = harness_moment(poses - dq, subdivisions, inputs)
        vectors.append((plus - minus) / (2 * np.deg2rad(step_deg)))
    return np.stack(vectors, axis=1)


def analyze(destination):
    sources()
    from joint_mount_chd25_mcp import FittedPlant

    inputs = harness_inputs()
    poses, labels, cases = campaign(inputs)
    plant = FittedPlant(LAYOUT)
    model = plant.model
    state = mujoco.MjData(model)
    gravity_moment = np.empty((len(poses), 6, 3))
    tool_jacobian = np.empty_like(gravity_moment)
    axial_gain = np.empty((len(poses), 6))
    for start in range(0, len(poses), 128):
        batch = poses[start : start + 128]
        gravity_moment[start : start + len(batch)] = harness_gravity_gradient(
            batch, inputs, 24, 0.025
        )
    for i, q in enumerate(poses):
        state.qpos[:] = np.radians(q)
        mujoco.mj_forward(model, state)
        rigid = model.body_subtreemass[plant.output_ids, None] * np.cross(
            state.xaxis, state.subtree_com[plant.output_ids] - state.xanchor
        )
        np.testing.assert_allclose(
            -rigid @ model.opt.gravity, state.qfrc_bias, atol=1e-8
        )
        gravity_moment[i] += rigid
        linear, rotational = np.empty((3, 6)), np.empty((3, 6))
        mujoco.mj_jac(
            model,
            state,
            linear,
            rotational,
            plant.load_point(state),
            model.body("flange").id,
        )
        tool_jacobian[i] = linear.T
        axial_gain[i] = rotational.T @ state.site("tcp").xmat.reshape(3, 3)[:, 2]
    # Independent bounds on force and tool-axis couple give the exact per-axis maximum at each pose.
    force_gain = np.linalg.norm(tool_jacobian, axis=2)
    orientations = dict(
        upright=np.array([0, 0, -G]), wall_x=np.array([-G, 0, 0]), any=None
    )
    rows = []
    witnesses = set()
    for mount, gravity in orientations.items():
        grav = (
            G * np.linalg.norm(gravity_moment, axis=2)
            if gravity is None
            else abs(gravity_moment @ gravity)
        )
        for couple in COUPLES:
            loads = grav + FORCE * force_gain + couple * abs(axial_gain)
            for axis, i in enumerate(np.argmax(loads, axis=0)):
                witnesses.add(int(i))
                case, move, label, station, sample = labels[i]
                rows.append(
                    dict(
                        mount=mount,
                        axis=axis + 1,
                        force_radius_N=FORCE,
                        axial_couple_limit_Nm=couple,
                        holding_Nm=float(loads[i, axis]),
                        gravity_Nm=float(grav[i, axis]),
                        force_Nm=float(FORCE * force_gain[i, axis]),
                        axial_gain=float(axial_gain[i, axis]),
                        case=case,
                        move=move,
                        operation=label,
                        station=station,
                        sample=sample,
                        pose_index=int(i),
                    )
                )
    # Re-evaluate both the rigid and cable first moments independently of the subtree cross product,
    # with finer quadrature and a smaller angular step at all limiting poses and a route sample.
    audit = np.unique([*witnesses, *np.linspace(0, len(poses) - 1, 31, dtype=int)])

    def total_first(qs):
        moment = harness_moment(qs, 48, inputs)
        for j, q in enumerate(qs):
            state.qpos[:] = np.radians(q)
            mujoco.mj_kinematics(model, state)
            moment[j] += model.body_mass @ state.xipos
        return moment

    refined = []
    h = 0.0125
    for dq in np.eye(6) * h:
        refined.append(
            (total_first(poses[audit] + dq) - total_first(poses[audit] - dq))
            / (2 * np.deg2rad(h))
        )
    error = (
        G
        * np.linalg.norm(
            np.stack(refined, axis=1) - gravity_moment[audit], axis=2
        ).max()
    )
    assert error < 0.015, error
    wrench_errors = []
    for row in rows:
        i, axis = row["pose_index"], row["axis"] - 1
        grad, jac, gain = (
            gravity_moment[i, axis],
            tool_jacobian[i, axis],
            axial_gain[i, axis],
        )
        g = orientations[row["mount"]]
        if g is None:
            g = -G * grad / max(np.linalg.norm(grad), 1e-15)
        sign = 1 if -grad @ g >= 0 else -1
        f = -sign * FORCE * jac / max(np.linalg.norm(jac), 1e-15)
        moment = -sign * np.sign(gain) * row["axial_couple_limit_Nm"]
        state.qpos[:] = np.radians(poses[i])
        mujoco.mj_forward(model, state)
        effort = np.zeros(6)
        mujoco.mj_applyFT(
            model,
            state,
            f,
            moment * state.site("tcp").xmat.reshape(3, 3)[:, 2],
            plant.load_point(state),
            model.body("flange").id,
            effort,
        )
        predicted = -grad @ g - effort[axis]
        wrench_errors.append(abs(abs(predicted) - row["holding_Nm"]))
    assert max(wrench_errors) < 1e-9
    destination.mkdir(exist_ok=True, parents=True)
    np.savez_compressed(
        destination / "pose-loads.npz",
        pose_deg=poses,
        first_moment_derivative_kg_m=gravity_moment,
        tool_translation_jacobian_m=tool_jacobian,
        axial_couple_gain=axial_gain,
    )
    with (destination / "axis-holding.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with (destination / "pose-index.csv").open("w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(
            ("pose_index", "case", "move", "operation", "station", "sample")
        )
        writer.writerows((i, *label) for i, label in enumerate(labels))
    report = dict(
        cases=cases,
        bare_tool_layout_sha256=LAYOUT.identity,
        unique_poses=len(poses),
        input_files={
            p.name: digest(p)
            for p in (
                DATA / "installed-selection.json",
                WORK / "full-span-design.json",
                WORK / "grip-replay.json",
                WORK / "grip-mass.json",
                next((POST / "chd-20").rglob("roboflex-25469/clamp-properties.json")),
            )
        },
        held_tool_mass_kg=LAYOUT.payload_kg,
        check_poses=len(audit),
        holding_witnesses=len(witnesses),
        refined_gravity_vector_difference_max_Nm=float(error),
        applied_wrench_difference_max_Nm=float(max(wrench_errors)),
    )
    (destination / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        json.dumps(
            {k: v for k, v in report.items() if k not in ("cases", "input_files")}
        ),
        flush=True,
    )


if __name__ == "__main__":
    analyze(Path(sys.argv[1]) if len(sys.argv) > 1 else DEST)
