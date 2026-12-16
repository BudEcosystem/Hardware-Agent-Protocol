"""Render the recorded HMS microscope frames in order, at a fixed intensity scale."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import numpy as np
from PIL import Image, ImageDraw, ImageFont

SIM = Path(__file__).resolve().parent / "generated/post-mount/chd-20/simulation"
FONTS = Path("/usr/share/fonts/truetype/dejavu")
TEXT = (224, 237, 236)
MUTED = (161, 184, 188)


def camera_video(folder, *, output=None):
    output = folder if output is None else output
    result = json.loads((folder / "result.json").read_bytes())
    replay = json.loads((folder / "replay.json").read_bytes())
    frames = result["transmission"]["exposure_dials"]
    moving = {
        s["frame"]["frame_id"]: (b["knob"], s["frame"]["sha256"])
        for b in result["motion_bursts"]
        for s in b["observations"]
    }
    ordered = sorted(frames, key=lambda k: int(k.rsplit("-", 1)[1]))
    assert (
        len(ordered)
        == replay["positions"] + replay["during_motion"]
        == len(replay["frames"])
    )
    assert len(moving) == replay["during_motion"]
    font = ImageFont.truetype(str(FONTS / "DejaVuSans.ttf"), 18)
    title = ImageFont.truetype(str(FONTS / "DejaVuSans-Bold.ttf"), 24)
    digits = ImageFont.truetype(str(FONTS / "DejaVuSansMono.ttf"), 22)
    cmd = [
        "ffmpeg",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pixel_format",
        "rgb24",
        "-video_size",
        "800x440",
        "-framerate",
        "12",
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output / "inspection.mp4"),
    ]
    stills = []
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder:
        for i, fid in enumerate(ordered):
            path = folder / "frames" / (fid + ".png")
            if (
                fid in moving
                and sha256(path.read_bytes()).hexdigest() != moving[fid][1]
            ):
                raise ValueError("moving frame digest differs")
            values = np.asarray(Image.open(path), dtype=np.float64)
            assert values.shape == (48, 48)
            pixels = np.clip(values * 255 / 4095, 0, 255).astype("uint8")
            camera = Image.fromarray(pixels).resize(
                (288, 288), Image.Resampling.NEAREST
            )
            image = Image.new("RGB", (800, 440), (18, 38, 45))
            draw = ImageDraw.Draw(image)
            draw.text(
                (30, 17), "CHD-20-100 microscope inspection", font=title, fill=TEXT
            )
            draw.text(
                (30, 56),
                "Recorded bead volume   /   simulated camera and arm",
                font=font,
                fill=MUTED,
            )
            image.paste(camera, (30, 98))
            draw.text(
                (34, 400),
                "48 × 48 px  ·  fixed 0–4095 DN display",
                font=font,
                fill=MUTED,
            )
            draw.text(
                (350, 103), f"Exposure {i + 1} of {len(ordered)}", font=title, fill=TEXT
            )
            status = (
                f"Turning {moving[fid][0]}" if fid in moving else "Stationary capture"
            )
            draw.text((350, 149), status, font=font, fill=(128, 223, 204))
            for j, (key, label) in enumerate(
                (
                    ("focus", "Focus"),
                    ("stage_x", "Stage X"),
                    ("stage_y", "Stage Y"),
                    ("light", "Light"),
                )
            ):
                y = 205 + j * 37
                draw.text((350, y), label, font=font, fill=MUTED)
                draw.text(
                    (530, y - 4), f"{frames[fid][key]:+8.2f}°", font=digits, fill=TEXT
                )
            draw.text(
                (350, 386), "12 exposures/s · time compressed", font=font, fill=MUTED
            )
            encoder.stdin.write(image.tobytes())
            if i in (0, len(ordered) - 1):
                stills.append(image)
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError("microscope video encoding failed")
    sheet = Image.new("RGB", (800, 880))
    for i, im in enumerate(stills):
        sheet.paste(im, (0, 440 * i))
    sheet.save(output / "first-and-last.png")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", nargs="?", default="signed-bead", choices=("signed-bead", "live-bead"))
    camera_video(SIM / "13000" / parser.parse_args().run)
