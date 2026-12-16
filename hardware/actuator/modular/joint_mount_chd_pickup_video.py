"""Render the installed pickup's complete native stream and the matched second Y movements."""

from contextlib import contextmanager
import json
import subprocess
import cv2
import numpy as np
from joint_mount_chd_installed_bom import OUT


def read(path):
    return json.loads(path.read_bytes())


def segments(name):
    root = OUT / name / "indexed-offset-bright/route-camera"
    return sorted(
        (f for f in root.iterdir() if f.is_dir() and f.name.isdigit()),
        key=lambda f: int(f.name),
    )


@contextmanager
def encoder(name, width, height, fps, expected):
    target = OUT / name
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-an",
        "-vcodec",
        "libx264",
        "-preset",
        "veryfast",
        "-threads",
        "2",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(target),
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as proc:
        try:
            yield proc.stdin
        finally:
            proc.stdin.close()
        if proc.wait():
            raise RuntimeError("video encoding failed")
    report = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=nb_frames",
            "-of",
            "default=nk=1:nw=1",
            str(target),
        ]
    )
    assert int(report) == expected


def frames(folder):
    native = folder / "native"
    cap = read(native / "capture.json")
    req = read(folder / "request.json")
    states = ["reference"] + read(folder / "review.json")["samples"]
    for f, state in zip(cap["frames"], states, strict=True):
        img = cv2.imread(str(native / f"{f['slot']}.png"), cv2.IMREAD_UNCHANGED)
        assert img.shape == (48, 48) and img.dtype == np.uint16
        center_ms = ((f["open_us"] + f["close_us"]) / 2 - cap["epoch_us"]) / 1000
        yield img, center_ms, state, req["knob"], f["slot"]


def label(canvas, text, xy, scale=0.55, color=(218, 229, 228)):
    cv2.putText(
        canvas, text, xy, cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA
    )


def picture(raw, limit):
    grey = np.clip(np.rint(raw * (255.0 / limit)), 0, 255).astype(np.uint8)
    return cv2.cvtColor(
        cv2.resize(grey, (288, 288), interpolation=cv2.INTER_NEAREST),
        cv2.COLOR_GRAY2BGR,
    )


def run():
    clean = segments("microscope-clean")
    fault = segments("microscope-y-slip")
    # One common scale across conditions, from a prespecified sample of the clean images.
    samples = [
        cv2.imread(str(f / f"native/{i}.png"), cv2.IMREAD_UNCHANGED)
        for f in clean
        for i in (0, 40, 79)
    ]
    limit = float(np.percentile(np.stack(samples), 99.8))
    counts = [len(read(f / "native/capture.json")["frames"]) for f in clean]
    assert set(counts) == {80}
    with encoder("microscope-clean.mp4", 576, 360, 100, sum(counts)) as stream:
        for i, folder in enumerate(clean, 1):
            for raw, ms, state, knob, slot in frames(folder):
                page = np.full((360, 576, 3), (31, 30, 25), np.uint8)
                page[56:344, 14:302] = picture(raw, limit)
                label(page, "Four-axis microscope inspection", (14, 31), 0.82)
                label(page, knob.replace("_", " ").upper(), (321, 96), 0.82)
                for text, y in [
                    (f"Turn {i} of {len(clean)}", 141),
                    (f"Shutter {slot + 1} of 80", 170),
                    (f"{ms:.1f} ms from burst start", 199),
                    (state, 238),
                    ("48 x 48 Mono12 ROI", 315),
                ]:
                    label(page, text, (322, y), 0.50)
                stream.write(page.tobytes())

    def second_y(entries):
        return [f for f in entries if read(f / "request.json")["knob"] == "stage_y"][1]

    a, b = second_y(clean), second_y(fault)
    assert (
        read(a / "request.json")["fixture"] == "clean"
        and read(b / "request.json")["fixture"] == "between"
    )
    with encoder("second-y-comparison.mp4", 632, 406, 25, 80) as stream:
        for pair in zip(frames(a), frames(b), strict=True):
            page = np.full((406, 632, 3), (31, 30, 25), np.uint8)
            label(page, "Second Y adjustment  |  quarter-speed replay", (13, 28), 0.73)
            for col, (raw, ms, state, _, slot) in enumerate(pair):
                x = 14 + col * 314
                page[68:356, x : x + 288] = picture(raw, limit)
                label(
                    page,
                    ("Clean control", "Injected specimen slip")[col],
                    (x, 55),
                    0.58,
                )
                label(
                    page,
                    f"{ms:.1f} ms   {state}",
                    (x, 383),
                    0.55,
                    (83, 164, 254) if state == "displaced" else (218, 229, 228),
                )
            stream.write(page.tobytes())
    (OUT / "video.json").write_text(
        json.dumps(
            dict(
                clean_native_frames=sum(counts),
                clean_fps=100,
                comparison_frames=80,
                comparison_fps=25,
                common_white_level_dn=limit,
                source_clean_y=int(a.name),
                source_fault_y=int(b.name),
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    run()
