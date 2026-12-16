"""Evaluate the drawn objective turret over a full rotation above the glass plane."""

import hashlib
import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from slide_path import hierarchy, local_mesh  # noqa: E402

LENSES = ("10x", "40x", "100x", "4x")
COMPONENTS = ("objective barrel", "grip", "magnification code", "front element")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_assembly():
    scene = bpy.data.scenes["02 · Installed workstation"]
    bpy.context.window.scene = scene
    scene.frame_set(1)
    datums, meshes, payload, cache = {}, {}, {}, {}
    for instance in bpy.context.evaluated_depsgraph_get().object_instances:
        obj = instance.object
        if not instance.is_instance or obj.hide_render:
            continue
        name = obj.name
        matrix = np.asarray(instance.matrix_world)
        if name in {"Revolving nosepiece", "Turret bearing"}:
            assert name not in datums
            datums[name] = matrix[:3, 3].copy()
        lens, _, part = name.partition(" • ")
        optical = lens in LENSES and part in COMPONENTS
        glass = name in {
            "Glass slide",
            "Coverslip",
            "Calibration target",
        } or name.startswith("Calibration target ruling")
        if not optical and not glass:
            continue
        if glass and "Specimen slide on stage" not in {
            p.name for p in hierarchy(obj.original)
        }:
            continue
        vertices, _ = local_mesh(obj, cache)
        world = vertices @ matrix[:3, :3].T + matrix[:3, 3]
        if optical:
            assert (lens, part) not in meshes
            meshes[lens, part] = world
            if part == "front element":
                datums[lens] = matrix[:3, 3].copy()
        else:
            payload[name] = float(world[:, 2].max())
    assert len(meshes) == len(LENSES) * len(COMPONENTS)
    assert {"Glass slide", "Coverslip", "Calibration target"} <= payload.keys()
    return datums, meshes, max(payload.values())


def coefficients(points, axis, pivot):
    relative = points - pivot
    axial = np.outer(relative @ axis, axis)
    radial = relative - axial
    return pivot + axial, radial, np.cross(axis, radial)


def main():
    source = Path(bpy.data.filepath)
    focus_report = HERE / "focus-reference/review/focus-fit.json"
    focus = json.loads(focus_report.read_text())
    assert focus["passed"] and focus["r4_source_sha256"] == sha(source)
    stage_high = float(focus["sweep"]["range_mm"][1])
    datums, meshes, glass = read_assembly()
    pivot = datums["Revolving nosepiece"]
    axis = datums["Turret bearing"] - pivot
    axis /= np.linalg.norm(axis)
    highest_glass = glass + stage_high
    rows = []
    for index, lens in enumerate(LENSES):
        pose = -index * math.pi / 2
        vertices = np.concatenate([meshes[lens, part] for part in COMPONENTS])
        z, cosine, sine = (v[:, 2] for v in coefficients(vertices, axis, pivot))
        # A linear coordinate reaches its minimum at a triangle vertex. Each
        # rotating vertex traces z = base + a*cos(theta) + b*sin(theta).
        minimum = z - np.hypot(cosine, sine)
        j = int(np.argmin(minimum))
        theta = math.atan2(-sine[j], -cosine[j])
        lower_bound = float(minimum[j])
        assert (
            abs(
                z[j]
                + cosine[j] * math.cos(theta)
                + sine[j] * math.sin(theta)
                - lower_bound
            )
            < 1e-8
        )
        grid = min(
            float((z + cosine * math.cos(t) + sine * math.sin(t)).min())
            for t in np.linspace(0, 2 * math.pi, 1440, endpoint=False)
        )
        assert -1e-8 <= grid - lower_bound < 0.001
        end = float((z + cosine * math.cos(pose) + sine * math.sin(pose)).min())
        center, c, s = coefficients(datums[lens].reshape(1, 3), axis, pivot)
        front = (center + math.cos(pose) * c + math.sin(pose) * s)[0]
        rows.append(
            dict(
                objective=lens,
                vertices=len(vertices),
                index_deg=math.degrees(pose) % 360,
                front_xy_offset_mm=round(
                    float(np.linalg.norm((front - datums["10x"])[:2])), 4
                ),
                indexed_glass_gap_mm=round(end - highest_glass, 4),
                full_turn_glass_gap_mm=round(lower_bound - highest_glass, 4),
                limiting_angle_deg=round(math.degrees(theta) % 360, 4),
            )
        )
    assert max(r["front_xy_offset_mm"] for r in rows) < 0.1
    assert (
        abs(
            rows[0]["indexed_glass_gap_mm"]
            - focus["geometry"]["optics"]["minimum_cover_to_objective_z_gap_mm"]
        )
        < 0.001
    )
    assert min(r["full_turn_glass_gap_mm"] for r in rows) > 0
    report = dict(
        assembly=source.name,
        assembly_sha256=sha(source),
        focus_report_sha256=sha(focus_report),
        payload_top_mm=round(glass, 4),
        evaluated_stage_rise_mm=stage_high,
        objectives=rows,
        scope="Mesh clearance to the infinite plane of the modeled covered slide. "
        "Working distance, oil, mount errors, stage coast and physical optics require measurements.",
    )
    output = HERE / "review/objective-clearance.json"
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(output, rows)


if __name__ == "__main__":
    main()
