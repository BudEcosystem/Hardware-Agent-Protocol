"""Render mounted motion from the published native using the approved detail views."""

import argparse
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector

# Each segment uses actual numbered frames, including end holds from the native run.
SHOTS = (
    (
        "Camera-selector",
        358,
        400,
        "Select the camera port",
        "AX08 · 42 motor pulses",
        "ocular_initial",
        None,
    ),
    (
        "Front-iris-link",
        439,
        495,
        "Open the aperture iris",
        "AX07 · 56 motor pulses",
        "camera_narrow",
        "camera_open",
    ),
    (
        "Front-iris-link",
        603,
        803,
        "Lower the condenser",
        "AX09 · 200 motor pulses",
        "camera_return",
        "condenser_lowered",
    ),
    (
        "Front-iris-link",
        811,
        1211,
        "Raise the condenser",
        "AX09 · 400 motor pulses",
        "condenser_lowered",
        "condenser_raised",
    ),
    (
        "Front-iris-link",
        1219,
        1419,
        "Return to the imaging plane",
        "AX09 · 200 motor pulses",
        "condenser_raised",
        "condenser_return",
    ),
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cameras", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    args.out.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    camera = bpy.data.objects.new(
        "Optical motion camera", bpy.data.cameras.new("Optical motion camera")
    )
    light = bpy.data.lights.new("Detail reflector", "AREA")
    light.energy = 74000
    light.shape = "DISK"
    light.size = 92
    fill = bpy.data.objects.new("Detail reflector", light)
    scene.collection.objects.link(fill)
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.type = "ORTHO"
    camera.data.clip_end = 2000
    camera.data.clip_start = 0.1
    poses = {r["name"]: r for r in json.loads(args.cameras.read_text())["views"]}
    scene.render.resolution_x = 720
    scene.render.resolution_y = 540
    scene.render.resolution_percentage = 100
    scene.render.use_persistent_data = True
    scene.cycles.samples = 9
    manifest = []
    for num, (name, start, end, title, caption, initial, final) in enumerate(SHOTS):
        cfg = poses[name]
        target = Vector(cfg["look_at_mm"])
        direction = (Vector(cfg["eye_mm"]) - target).normalized()
        camera.location = Vector(cfg["eye_mm"])
        camera.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
        camera.data.ortho_scale = cfg["ortho_width_mm"]
        fill.location = Vector(cfg["fill_light_mm"])
        fill.data.energy = cfg["fill_light_energy"]
        fill.data.size = cfg["fill_light_size_mm"]
        fill.rotation_euler = (
            (target - fill.location).to_track_quat("-Z", "Y").to_euler()
        )
        frames = [round(start + (end - start) * i / 12) for i in range(13)]
        for f in frames:
            scene.frame_set(f)
            path = args.out / f"{num}-{f}.png"
            scene.render.filepath = str(path)
            bpy.ops.render.render(write_still=True)
        manifest.append(
            dict(
                sequence=num,
                title=title,
                caption=caption,
                frames=frames,
                initial=initial,
                final=final,
            )
        )
    (args.out / "shots.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
