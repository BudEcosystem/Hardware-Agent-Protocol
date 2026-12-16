"""Audit a reopened fit study against the original scene and the native motor receipts."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Matrix

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "service-fit/workstation"))
sys.path.insert(0, str(HERE.parents[2]))
import check as station
from triAct.design import beam_geometry, iris_geometry

DONOR = HERE.parent / "service-fit/workstation/review/Low-play-workstation.blend"


def meshes_at_review(path):
    bpy.ops.wm.open_mainfile(filepath=str(path))
    bpy.context.scene.frame_set(350)
    parts, _ = station.gather()
    signatures = Counter(
        (p.instance_root, p.name, p.local, tuple(p.matrix.ravel())) for p in parts
    )
    return station.stationdata(), station.studio(), signatures


ROTARY_WITNESSES = ("Spindle | 05 D-bore handwheel", "Service | 17T steel split pinion")


def rotary_instances():
    """Read the transforms of the actual wheel and pinion rendered at both stations."""
    items = {}
    for inst in bpy.context.evaluated_depsgraph_get().object_instances:
        if not inst.parent or inst.parent.name not in (
            "Aperture iris",
            "Optical path selector",
            "Condenser height",
        ):
            continue
        part = inst.object.original.get("service_fit_part")
        if part in ROTARY_WITNESSES:
            items[(inst.parent.name, part)] = inst.matrix_world.copy()
    assert len(items) == 6, items.keys()
    return items


def native_motion(evidence, tip_height, original_parts):
    scene = bpy.context.scene
    iris = bpy.data.objects["Aperture lever tip"]
    selector = bpy.data.objects["Selector grip"]
    wire = bpy.data.objects["AX08 | Continuous NiTi core"]
    motors = {"iris_pct": "Aperture iris", "beam_path": "Optical path selector"}
    zero = evidence["calibration"]["crank_zero_degrees"]
    angles = zero.copy()
    frame = 350
    seen = []

    def check(frame, angles):
        scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        crank = angles["iris_pct"]
        selector_angle = angles["beam_path"]
        travel = beam_geometry.selector_travel_mm(selector_angle)
        lever = iris_geometry.lever_angle_deg(crank)
        tip = iris.evaluated_get(graph).matrix_world.translation
        expected = iris_geometry.front_positions(lever)[0]
        assert np.allclose(tip, (*expected, tip_height), atol=5e-4, rtol=0), (
            frame,
            tip,
            expected,
        )
        grip_x = selector.evaluated_get(graph).matrix_world.translation.x
        assert abs(grip_x - selector["AX08_pushed_x"] - travel) < 5e-4, (
            frame,
            grip_x,
            travel,
        )
        rendered_parts = rotary_instances()
        part_error = 0
        for axis, root in motors.items():
            carrier = bpy.data.objects[
                "Link drive / " + root + " / output carrier"
            ].evaluated_get(graph)
            a = np.degrees(float(carrier.rotation_euler.z))
            assert abs(a - angles[axis]) < 1e-4, (frame, root, a, angles[axis])
            pinion = bpy.data.objects[
                "Link drive / " + root + " / motor carrier"
            ].evaluated_get(graph)
            matrix = np.asarray(pinion.matrix_local)
            angle = np.degrees(np.arctan2(matrix[1, 0], matrix[0, 0]))
            assert abs((angle + a * 45 / 17 + 180) % 360 - 180) < 1e-4, (root, angle, a)
            registration = bpy.data.objects[root].matrix_world
            pivot = Matrix.Translation((-15.5, 0, 0))
            for part, turn in zip(
                ROTARY_WITNESSES,
                (
                    Matrix.Rotation(np.radians(a), 4, "Z"),
                    pivot
                    @ Matrix.Rotation(np.radians(-a * 45 / 17), 4, "Z")
                    @ pivot.inverted(),
                ),
            ):
                expected_part = (
                    registration
                    @ turn
                    @ registration.inverted()
                    @ original_parts[(root, part)]
                )
                error = float(
                    np.max(
                        np.abs(
                            np.asarray(expected_part)
                            - np.asarray(rendered_parts[(root, part)])
                        )
                    )
                )
                assert error < 2e-4, (frame, root, part, error)
                part_error = max(part_error, error)
        verts = wire.evaluated_get(graph).data.vertices
        lower, upper = [
            np.array([v.co[:] for v in ring]).mean(axis=0)
            for ring in (verts[:32], verts[-32:])
        ]
        return dict(
            frame=frame,
            max_wheel_and_pinion_matrix_difference=part_error,
            input_degrees=angles.copy(),
            selector_outward_mm=travel,
            iris_tip_mm=list(tip),
            iris_lever_degrees=lever,
            lower_wire_end_mm=lower.tolist(),
            upper_wire_end_mm=upper.tolist(),
        )

    seen.append(check(frame, angles))
    for move in evidence["moves"]:
        which = {"AX07": "iris_pct", "AX08": "beam_path"}[move["pod_axis"]]
        count = abs(move["arguments"]["pulses"])
        end = next(
            row["detail"]["crank_deg"]
            for row in evidence["physical_effects"]
            if row["cause"] == move["id"]
        )
        start = angles[which]
        frame += 8
        for i in sorted({1, count // 2, count}):
            angles[which] = start + (end - start) * i / count
            seen.append(check(frame + i, angles))
        frame += count
    first = seen[0]
    direction = np.array([0.0, beam_geometry.LOWER_Y, beam_geometry.LOWER_Z])
    for r in seen:
        d = r["selector_outward_mm"] - first["selector_outward_mm"]
        assert np.allclose(
            np.subtract(r["lower_wire_end_mm"], first["lower_wire_end_mm"]),
            -d * direction,
            atol=5e-4,
            rtol=0,
        )
        assert np.allclose(
            np.subtract(r["upper_wire_end_mm"], first["upper_wire_end_mm"]),
            [0, 0, d],
            atol=5e-4,
            rtol=0,
        )
    scene.frame_set(350)
    return seen


def native_height(evidence, original_parts):
    scene = bpy.context.scene
    host = bpy.data.objects["Condenser | native height knob rotation"]
    moving = [
        "Aperture lever tip",
        "Abbe condenser",
        "Condenser carrier",
        "Iris drive | Front 12 mm link",
    ]
    fixed = ["Iris drive | Ten millimetre D crank", "Selector grip"]
    wires = [
        bpy.data.objects["Iris drive | " + name]
        for name in (
            "Fixed 2 mm sheath with 1.04 mm lumen",
            "Continuous 0.8128 mm inner core",
        )
    ]

    def endpoints(o):
        current = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
        vertices = current.data.vertices
        return np.array([[*current.matrix_world @ v.co] for v in vertices[:24]]).mean(
            0
        ), np.array([[*current.matrix_world @ v.co] for v in vertices[-24:]]).mean(0)

    scene.frame_set(603)
    initial = {
        name: np.array(bpy.data.objects[name].matrix_world.translation)
        for name in moving + fixed
    }
    neutral_ends = [endpoints(w) for w in wires]
    pos = 0
    frame = 603
    cases = []
    program = evidence["condenser_tour"]
    reg = bpy.data.objects["Condenser height"].matrix_world
    pivot = Matrix.Translation((-15.5, 0, 0))
    for move in program["moves"]:
        count = move["operation"]["arguments"]["pulses"]
        for step in (1, abs(count) // 2, abs(count)):
            pulse = pos + (step if count > 0 else -step)
            h = pulse * program["mm_per_pulse"]
            rad = np.radians(pulse * program["shaft_degrees_per_pulse"])
            scene.frame_set(frame + step)
            assert abs(np.asarray(host.matrix_world)[1, 1] - np.cos(rad)) < 1e-5
            actual = rotary_instances()
            for part, r in zip(
                ROTARY_WITNESSES,
                (
                    Matrix.Rotation(rad, 4, "Z"),
                    pivot @ Matrix.Rotation(-rad * 45 / 17, 4, "Z") @ pivot.inverted(),
                ),
            ):
                expected = (
                    reg
                    @ r
                    @ reg.inverted()
                    @ original_parts[("Condenser height", part)]
                )
                assert (
                    np.max(
                        np.abs(
                            np.asarray(expected)
                            - np.asarray(actual[("Condenser height", part)])
                        )
                    )
                    < 2e-4
                ), (part, h)
            for name in moving + fixed:
                delta = (
                    np.array(bpy.data.objects[name].matrix_world.translation)
                    - initial[name]
                )
                assert np.allclose(
                    delta, [0, 0, h if name in moving else 0], rtol=0, atol=5e-4
                ), (name, h, delta)
            for w, (base_start, base_end) in zip(wires, neutral_ends):
                start, end = endpoints(w)
                assert np.allclose(start, base_start, rtol=0, atol=5e-4), (
                    w.name,
                    "rear",
                    h,
                    start - base_start,
                )
                assert np.allclose(end - base_end, [0, 0, h], rtol=0, atol=5e-4), (
                    w.name,
                    "front",
                    h,
                    end - base_end,
                )
            cases.append(
                dict(
                    frame=frame + step,
                    pulses_from_nominal=pulse,
                    observed_height_mm=h,
                    lever_tip_mm=list(
                        bpy.data.objects[moving[0]].matrix_world.translation
                    ),
                )
            )
        pos += count
        frame += abs(count) + 8
    assert pos == 0
    scene.frame_set(350)
    return cases


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    native = Path(bpy.data.filepath)
    old_roots, old_lights, old = meshes_at_review(DONOR)
    original_parts = rotary_instances()
    tip_height = bpy.data.objects["Aperture lever tip"].matrix_world.translation.z
    new_roots, new_lights, new = meshes_at_review(native)
    assert len(new_roots) == 9 and old_roots.keys() == new_roots.keys()
    assert all(np.array_equal(old_roots[k][1], new_roots[k][1]) for k in old_roots)
    assert old_lights == new_lights
    common = old & new
    fixed = [
        n
        for n in old_roots
        if n not in ("Aperture iris", "Optical path selector", "Condenser height")
    ]
    for k in fixed:
        assert Counter({v: n for v, n in old.items() if v[0] == k}) == Counter(
            {v: n for v, n in new.items() if v[0] == k}
        ), k
    evidence = HERE / "review/Optical-tour.json"
    cases = native_motion(json.loads(evidence.read_text()), tip_height, original_parts)
    height_cases = native_height(json.loads(evidence.read_text()), original_parts)
    result = dict(
        native_sha256=station.sha(native),
        donor_sha256=station.sha(DONOR),
        native_tour_sha256=station.sha(evidence),
        desktop_stations=list(new_roots),
        identical_complete_drive_stations=fixed,
        identical_rendered_meshes_and_world_transforms=sum(common.values()),
        cameras_and_lights_preserved=len(old_lights),
        external_dependencies=station.physical_deps(),
        kinematic_witnesses=cases,
        condenser_height_witnesses=height_cases,
    )
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
