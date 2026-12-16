"""Stage-specific 3264×2448/15 gate, with the same device, MJPEG and source-time checks as distal_reader.uvc."""

import io, json, re, subprocess, hashlib
from PIL import Image


def capture_setup(station):
    c = station["camera"]
    if station["shape"] != [2448, 3264] or c.get("frame_interval") != [1, 15]:
        raise ValueError("Enroll UB0240 at 3264 × 2448 progressive MJPEG, 15 frames/s.")
    for name, lo, hi in (
        ("focus", 0, 2**31 - 1),
        ("exposure_100us", 1, 666),
        ("gain", 0, 2**31 - 1),
        ("settle_ms", 0, 3000),
        ("pipeline_ms", 1, 1000),
        ("cadence_tolerance_us", 1, 16000),
    ):
        if type(c.get(name)) is not int or not lo <= c[name] <= hi:
            raise ValueError(f"Invalid measured UVC setting {name}.")
    extra = c.get("processing_controls")
    fixed = {
        "focus_auto": 0,
        "exposure_auto": 1,
        "focus": c["focus"],
        "exposure_100us": c["exposure_100us"],
        "gain": c["gain"],
    }
    if (
        not isinstance(extra, dict)
        or set(extra) & set(fixed)
        or any(
            not isinstance(k, str)
            or not re.fullmatch(r"[a-z_]+", k)
            or type(v) is not int
            or not -(2**31) <= v < 2**31
            for k, v in extra.items()
        )
        or not isinstance(c.get("helper_sha256"), str)
        or not re.fullmatch("[a-f0-9]{64}", c["helper_sha256"])
    ):
        raise ValueError(
            "Enroll the helper SHA-256 and each available fixed processing control."
        )
    return {**fixed, **extra}


def parse_burst(data, issued, received, setup, controls, backend):
    stream = io.BytesIO(data)
    line = stream.readline(8193)
    if len(line) > 8192 or not line.startswith(b"UVC2 ") or not line.endswith(b"\n"):
        raise ValueError("Missing calibrated UVC mode readback.")
    mode = json.loads(line[5:])
    if mode != {
        "backend": backend,
        "width": 3264,
        "height": 2448,
        "fourcc": "MJPG",
        "period": [1, 15],
        "controls": controls,
    }:
        raise ValueError(
            "Captured UVC mode or processing controls differ from enrollment."
        )
    frames, timing = [], []
    for _ in range(2):
        header = re.fullmatch(
            rb"FRAME (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)\n", stream.readline(160)
        )
        if not header:
            raise ValueError("Truncated or invalid UVC burst header.")
        sequence, stamp, start, dequeued, flags, size = map(int, header.groups())
        if (
            not 0 <= sequence < 2**32
            or not issued <= start <= stamp <= dequeued <= received
            or stamp - start < (setup["settle_ms"] + setup["pipeline_ms"]) * 1_000_000
            or dequeued - stamp > setup["pipeline_ms"] * 1_000_000
            or flags & 0xE000 != 0x2000
            or flags & 0x70000 not in (0, 0x10000)
            or flags & 0x40
            or not 4 <= size <= 32_000_000
        ):
            raise ValueError("UVC frame lacks a qualified capture time or buffer.")
        jpg = stream.read(size)
        if (
            len(jpg) != size
            or not jpg.startswith(b"\xff\xd8")
            or not jpg.endswith(b"\xff\xd9")
        ):
            raise ValueError("Invalid native MJPEG payload.")
        try:
            with Image.open(io.BytesIO(jpg)) as image:
                if image.format != "JPEG" or image.size != (3264, 2448):
                    raise ValueError("Unexpected frame geometry")
        except (OSError, ValueError) as exc:
            raise ValueError(
                "Native JPEG cannot be decoded at the enrolled geometry."
            ) from exc
        frames.append(jpg)
        timing.append(
            dict(
                sequence=sequence,
                timestamp_ns=stamp,
                stream_start_ns=start,
                dequeued_ns=dequeued,
                flags=flags,
                jpeg_sha256=hashlib.sha256(jpg).hexdigest(),
            )
        )
    a, b = timing
    if (
        stream.read(1)
        or a["stream_start_ns"] != b["stream_start_ns"]
        or a["dequeued_ns"] > b["dequeued_ns"]
        or b["sequence"] != (a["sequence"] + 1) % 2**32
        or abs(b["timestamp_ns"] - a["timestamp_ns"] - 66_666_667)
        > setup["cadence_tolerance_us"] * 1000
        or a["jpeg_sha256"] == b["jpeg_sha256"]
    ):
        raise ValueError(
            "The camera frames do not form two distinct, fresh exposures at the enrolled cadence."
        )
    # A truncated entropy scan with an added EOI can pass a tolerant JPEG load.
    # Decode the exact original pair and require two outputs without concealment.
    try:
        strict = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-nostats",
                "-loglevel",
                "error",
                "-xerror",
                "-err_detect",
                "explode",
                "-threads",
                "1",
                "-protocol_whitelist",
                "pipe",
                "-f",
                "mjpeg",
                "-i",
                "pipe:0",
                "-an",
                "-progress",
                "pipe:1",
                "-f",
                "null",
                "-",
            ],
            input=b"".join(frames),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=2,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise ValueError(
            "The strict MJPEG decoder is unavailable or timed out."
        ) from exc
    reported = re.findall(rb"^frame=(\d+)$", strict.stdout, re.MULTILINE)
    if (
        strict.returncode
        or not reported
        or reported[-1] != b"2"
        or b"progress=end" not in strict.stdout
    ):
        raise ValueError(
            "Native JPEG entropy data could not be strictly decoded as two frames."
        )
    return frames, mode, timing
