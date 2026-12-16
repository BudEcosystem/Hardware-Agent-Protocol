"""Photograph the four installed interfaces without removing surrounding instrument parts."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector

# Eye and aim are installed stand millimetres. The first candidate is a working-side view.
VIEWS = {
    "Rear-iris-crank": (
        (-119, -3, 171),
        (-49, 78, 141),
        76,
        [
            "Iris drive | Ten millimetre D crank",
            "Iris drive | Rear 14 mm link",
            "Iris drive | Rear piston with fork and core socket",
            "Iris drive | Rear housing ferrule",
        ],
    ),
    "Front-iris-link": (
        (103, -85, 81),
        (24, -29, 108),
        66,
        [
            "Iris drive | Front 12 mm link",
            "Iris drive | Front piston and threaded eye",
            "Iris drive | Tip socket with lever-entry relief",
            "Iris drive | Condenser collar front half",
        ],
    ),
    "Camera-selector": (
        (136, -58, 285),
        (44, -19, 269),
        83,
        [
            "AX08 | B11 Upper selector jaw and cam slot",
            "AX08 | B07 Photo collar and terminal arm",
            "AX08 | B09 Slot rider M2 pin",
            "AX08 | B12 M5 fine top ferrule",
        ],
    ),
    "Condenser-stay": (
        (-137, -80, 48),
        (-55, 17, 67),
        93,
        [
            "Condenser | yoke bridge and M4 seat",
            "Condenser | lower yoke keeper",
            "Condenser | integral short fork",
            "Condenser | front yoke clamp M3",
        ],
    ),
}


def view(scene, camera, name, folder, preset):
    eye, center, width, names = VIEWS[name]
    target = Vector(center)
    initial = Vector(eye) - target
    graph = bpy.context.evaluated_depsgraph_get()
    if preset:
        target = Vector(preset["look_at_mm"])
        initial = Vector(preset["eye_mm"]) - target
    distance = initial.length if preset else 220.0
    sample = {}
    # Some parts live in collection instances. Gather their evaluated world coordinates.
    for inst in graph.object_instances:
        obj = inst.object
        label = obj.original.name
        if label not in names or not obj.data or obj.type != "MESH":
            continue
        idx = [round(n) for n in np.linspace(0, len(obj.data.polygons) - 1, 45)]
        sample[label] = [inst.matrix_world @ obj.data.polygons[i].center for i in idx]
    assert len(sample) == len(names), (name, sample.keys(), names)
    directions = [initial.normalized()]
    for height in () if preset else (-20, -6, 10, 25, 40):
        for angle in range(0, 360, 15):
            az, el = math.radians(angle), math.radians(height)
            directions.append(
                Vector(
                    (
                        math.cos(az) * math.cos(el),
                        math.sin(az) * math.cos(el),
                        math.sin(el),
                    )
                )
            )

    def score(direction):
        visible = []
        for label in names:
            points = sample[label]
            count = 0
            for pt in points:
                depth = distance + (target - pt).dot(direction)
                if depth <= 0.1:
                    continue
                found, _, _, _, obj, _ = scene.ray_cast(
                    graph, pt + depth * direction, -direction, distance=depth + 0.03
                )
                if found and obj.name == label:
                    count += 1
            visible.append(count / len(points))
        # Prefer a view of the whole working interface. The weak side preference only breaks close results.
        objective = (
            sum(min(v, 0.62) for v in visible)
            + min(visible) * 0.55
            + 0.025 * direction.dot(initial.normalized())
        )
        return objective, visible

    best, visible, direction = max(
        ((*score(d), d) for d in directions), key=lambda v: v[0]
    )
    assert sum(v >= 0.2 for v in visible) >= 2, (name, visible)
    camera.location = target + direction * distance
    camera.rotation_euler = (
        (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    )
    camera.data.ortho_scale = width
    scene.camera = camera
    fill = scene.objects["Detail reflector"]
    if preset:
        width = preset.get("ortho_width_mm", width)
        camera.data.ortho_scale = width
    radius = 33 if distance < 60 else 105
    offset = Vector((-14, 9, 0) if distance < 60 else (-23, 32, 0))
    fill.data.energy = 21000 if distance < 60 else 74000
    fill.data.size = 55 if distance < 60 else 92
    fill.location = (
        target + direction * radius + camera.rotation_euler.to_matrix() @ offset
    )
    fill.rotation_euler = (target - fill.location).to_track_quat("-Z", "Y").to_euler()
    scene.render.filepath = str(folder / (name + ".png"))
    bpy.ops.render.render(write_still=True)
    return dict(
        name=name,
        look_at_mm=list(target),
        eye_mm=list(camera.location),
        ortho_width_mm=width,
        frame=scene.frame_current,
        visible_surface_sample_fractions=dict(zip(names, visible)),
        geometry_overrides=[],
        fill_light_mm=list(fill.location),
        fill_light_energy=fill.data.energy,
        fill_light_size_mm=fill.data.size,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--preview", action="store_true")
    parser.add_argument(
        "--preset",
        type=Path,
        help="Reuse evaluated camera directions from an earlier composition.",
    )
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    native = Path(bpy.data.filepath)
    args.out.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    scene.frame_set(495)
    cam = bpy.data.cameras.new("Linkage detail")
    camera = bpy.data.objects.new("Linkage detail", cam)
    scene.collection.objects.link(camera)
    light = bpy.data.lights.new("Detail reflector", "AREA")
    light.energy = 74000
    light.shape = "DISK"
    light.size = 92
    reflector = bpy.data.objects.new("Detail reflector", light)
    scene.collection.objects.link(reflector)
    cam.type = "ORTHO"
    cam.clip_start = 0.1
    cam.clip_end = 2000
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 900
    scene.render.resolution_percentage = 27 if args.preview else 100
    scene.cycles.samples = 3 if args.preview else 40
    presets = (
        {r["name"]: r for r in json.loads(args.preset.read_text())["views"]}
        if args.preset
        else {}
    )
    rows = [view(scene, camera, name, args.out, presets.get(name)) for name in VIEWS]
    report = dict(
        native_sha256=hashlib.sha256(native.read_bytes()).hexdigest(),
        views=rows,
        cycles_samples=scene.cycles.samples,
        preview=args.preview,
    )
    (args.out / "Detail-views.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
