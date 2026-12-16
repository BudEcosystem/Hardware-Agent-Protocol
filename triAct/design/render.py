"""Render a Blender review scene by two-digit prefix or render the full set."""

import argparse
from pathlib import Path
import sys

import bpy


def configure_device():
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for backend in ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI"):
        try:
            prefs.compute_device_type = backend
            prefs.refresh_devices()
        except (TypeError, RuntimeError):
            continue
        accelerators = [d for d in prefs.devices if d.type == backend]
        if accelerators:
            for d in prefs.devices:
                d.use = d.type == backend
            return "GPU"
    return "CPU"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scene", nargs="+")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--scale", type=int, default=100)
    parser.add_argument("--samples", type=int, default=40)
    parser.add_argument("--out", type=Path, default=Path(bpy.data.filepath).parent)
    args = parser.parse_args(
        sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    )
    prefixes = args.scene or ["01"]
    device = configure_device()
    args.out.mkdir(parents=True, exist_ok=True)
    for sc in sorted(bpy.data.scenes, key=lambda x: x.name):
        if not sc.camera or (not args.all and sc.name[:2] not in prefixes):
            continue
        bpy.context.window.scene = sc
        sc.frame_set(sc.get("poster_frame", 1))
        sc.cycles.device = device
        sc.cycles.samples = args.samples
        sc.render.resolution_percentage = args.scale
        name = sc.name.replace(" · ", "-").replace(" ", "-").lower() + ".png"
        sc.render.filepath = str((args.out / name).resolve())
        print(f"Rendering {name} with {device}", flush=True)
        bpy.ops.render.render(write_still=True, scene=sc.name)


if __name__ == "__main__":
    main()
