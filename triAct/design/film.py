"""Render the two keyframed mechanical studies. Requires ffmpeg on PATH."""

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render import configure_device


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scene", choices=["05", "08"], required=True)
    parser.add_argument("--out", type=Path, default=Path(bpy.data.filepath).parent)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    scene = next(s for s in bpy.data.scenes if s.name.startswith(args.scene))
    bpy.context.window.scene = scene
    scene.cycles.device = configure_device()
    if (
        scene.cycles.device == "GPU"
        and bpy.context.preferences.addons["cycles"].preferences.compute_device_type
        == "OPTIX"
    ):
        scene.cycles.denoiser = "OPTIX"
    scene.cycles.samples = 14
    scene.cycles.use_denoising = True
    scene.render.use_persistent_data = True
    scene.render.resolution_x = 1080
    scene.render.resolution_y = 676
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.compression = 10
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    filename = ("slide-exchange" if args.scene == "05" else "manual-takeover") + ".mp4"
    # Sample every other source frame. The encoded 12 fps keeps the timing of
    # the native 24 fps study; repeat frames for browser-friendly playback.
    frames = list(range(1, scene.frame_end + 1, 2))
    if frames[-1] != scene.frame_end:
        frames.append(scene.frame_end)
    with tempfile.TemporaryDirectory(prefix="triact-frames-") as path:
        for i, frame in enumerate(frames):
            scene.frame_set(frame)
            scene.render.filepath = str(Path(path) / f"{i:04}.png")
            bpy.ops.render.render(write_still=True, scene=scene.name)
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-y",
                "-framerate",
                "12",
                "-i",
                str(Path(path) / "%04d.png"),
                "-vf",
                "fps=24",
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "17",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(out / filename),
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
