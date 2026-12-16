"""Edit and verify the native Gemko movement shots and the eight recorded simulated camera exposures."""

import argparse
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

P = Path(__file__).resolve().parent
R = P / "review"
FONT = P.parents[1] / "console/static/dm-sans.woff2"
SIZE = 1280, 720
FPS = 24
SOURCE_FPS = 8
BG, PAPER = "#f5f5ee", "#fbfbf6"
INK, SECONDARY, RULE, GREEN, ORANGE = (
    "#1a302f",
    "#485d59",
    "#c9d1c9",
    "#17655e",
    "#b84f32",
)
SENSOR_XY = (849, 322)
AXIS_NAMES = {
    "AX08": "Photo path selector",
    "AX07": "Aperture iris",
    "AX09": "Condenser height",
}
TITLES = [
    ["Select the", "camera port"],
    ["Open the", "aperture iris"],
    ["Lower the", "condenser"],
    ["Raise the", "condenser"],
    ["Return to the", "imaging plane"],
]
VIEW_NAMES = ["Mounted photo path selector"] + [
    "Mounted condenser and iris linkage"
] * 4
EXPOSURES = [
    "ocular_initial",
    "camera_narrow",
    "camera_open",
    "ocular_return",
    "camera_return",
    "condenser_lowered",
    "condenser_raised",
    "condenser_return",
]
STOP_PAIRS = [(358, 400), (439, 495), (603, 803), (811, 1211), (1219, 1419)]
LABELS = [
    ("ocular_initial", None),
    ("camera_narrow", "camera_open"),
    ("camera_return", "condenser_lowered"),
    ("condenser_lowered", "condenser_raised"),
    ("condenser_raised", "condenser_return"),
]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text())


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


@lru_cache(maxsize=None)
def font(px, weight):
    f = ImageFont.truetype(str(FONT), px)
    f.set_variation_by_axes([min(max(px, 9), 40), weight])
    return f


def text(draw, point, value, size=20, weight=450, colour=INK, anchor="lt"):
    draw.text(point, value, font=font(size, weight), fill=colour, anchor=anchor)


def header(d):
    text(d, (36, 25), "TriAct", 39, 720)
    d.line((157, 30, 157, 59), fill=RULE, width=2)
    text(d, (177, 36), "Optical controls", 21, 540, SECONDARY)
    text(d, (1243, 39), "GEMKO  /  NATIVE SIMULATION", 16, 690, GREEN, "rt")
    d.line((36, 79, 1244, 79), fill=RULE, width=1)


def show_frame(im, source, box, contain=False):
    target = (box[2] - box[0], box[3] - box[1])
    if contain:
        tile = ImageOps.contain(source, target, Image.Resampling.LANCZOS)
    else:
        tile = ImageOps.fit(source, target, Image.Resampling.LANCZOS)
    x = box[0] + (target[0] - tile.width) // 2
    y = box[1] + (target[1] - tile.height) // 2
    im.paste(tile, (x, y))


def asset(path):
    with Image.open(path) as im:
        return im.convert("RGB")


def photo_meta(record):
    s = record["settings"]
    side = "Eyepieces" if s["beam_path"] == "ocular" else "Camera"
    return f"Path to {side.lower()}  ·  iris {s['iris_pct']:.1f}%"


class Evidence:
    def __init__(self):
        self.timeline = read(R / "Timeline.json")
        t = self.tour = read(R / "Optical-tour.json")
        self.native = sha(R / "Linked-workstation.blend")
        self.tour_sha = sha(R / "Optical-tour.json")
        review = read(R / "Combined-validation.json")
        overview = read(R / "Operator-render.json")
        require(
            self.native
            == self.timeline["native_sha256"]
            == review["native_sha256"]
            == overview["native_sha256"]
            == read(R / "Details/Detail-views.json")["native_sha256"],
            "native scene receipts disagree",
        )
        require(
            self.tour_sha
            == self.timeline["camera_evidence_sha256"]
            == review["native_tour_sha256"],
            "timeline points at a different optical run",
        )
        require(
            sha(R / "Linked-workstation.png") == overview["image_sha256"]
            and overview["frame"] == 350,
            "overview mismatch",
        )
        self.archive = R / t["frame_archive"]
        require(sha(self.archive) == t["archive_sha256"], "raw archive digest mismatch")
        self.records = t["frames"]
        self.images = {}
        with np.load(self.archive, allow_pickle=False) as a:
            require(
                set(a.files) == set(self.records) == set(EXPOSURES),
                "expected eight independent captures",
            )
            for k in EXPOSURES:
                raw = a[k]
                r = self.records[k]
                require(
                    raw.shape == (256, 256)
                    and raw.dtype == np.uint16
                    and raw.max() <= 4095
                    and hashlib.sha256(raw.tobytes()).hexdigest() == r["sha256"]
                    and np.median(raw) == r["median"],
                    f"invalid original photosites: {k}",
                )
                encoded = ((raw.astype(np.uint32) * 255 + 2047) // 4095).astype(
                    np.uint8
                )
                self.images[k] = Image.fromarray(encoded).convert("RGB")
        for field in ("sha256", "camera_operation_id", "frame"):
            require(
                len({row[field] for row in self.records.values()}) == 8,
                "duplicate exposure identity",
            )
        all_stops = self.timeline["stops"] + self.timeline["condenser_tour"]["stops"]
        self.stops = {s["frame"]: s for s in all_stops}
        self.exposure_frames = {
            s["exposure"]: s["frame"] for s in all_stops if "exposure" in s
        }
        require(
            set(self.exposure_frames) == set(EXPOSURES),
            "capture stop missing from native tour",
        )
        self.moves = {
            r["id"]: r
            for r in [
                *t["moves"],
                *(m["operation"] for m in t["condenser_tour"]["moves"]),
            ]
        }

    def sensor(self, im, key, point=SENSOR_XY):
        im.paste(self.images[key], point)
        d = ImageDraw.Draw(im)
        x, y = point
        d.rectangle((x - 1, y - 1, x + 256, y + 256), outline="#93a49d", width=1)

    def scale(self, d, x, y):
        for i in range(256):
            v = 255 - i
            d.line((x, y + i, x + 10, y + i), fill=(v, v, v))
        d.rectangle((x - 1, y - 1, x + 11, y + 256), outline=RULE)
        text(d, (x + 20, y), "4,095", 15, 520, SECONDARY)
        text(d, (x + 20, y + 243), "0", 15, 520, SECONDARY)
        text(d, (x + 20, y + 118), "DN", 14, 650, SECONDARY)


def cover(ev):
    im = Image.new("RGB", SIZE, BG)
    d = ImageDraw.Draw(im)
    header(d)
    show_frame(im, asset(R / "Linked-workstation.png"), (28, 101, 823, 652), True)
    d.line((819, 112, 819, 642), fill=RULE)
    text(d, (850, 135), "THE INSTALLED WORKSTATION", 16, 720, GREEN)
    for i, t in enumerate(("Motorised", "microscope", "optics")):
        text(d, (847, 192 + 72 * i), t, 61, 630)
    text(d, (850, 458), "Photo path, aperture and", 24, 480)
    text(d, (850, 491), "condenser height.", 24, 480)
    text(d, (850, 564), "Compiled controller motion", 18, 560, SECONDARY)
    text(d, (850, 591), "with recorded simulated exposures", 18, 450, SECONDARY)
    text(d, (37, 675), "Installed CAD assembly  ·  Operator view", 17, 500, SECONDARY)
    return im


def evidence_panel(im, ev, key, mode):
    d = ImageDraw.Draw(im)
    x, y = SENSOR_XY
    text(d, (x, y - 34), "SIMULATED CAMERA", 14, 730, GREEN)
    if key:
        ev.sensor(im, key)
        ev.scale(d, x + 278, y)
        r = ev.records[key]
        text(d, (x, 594), f"Median {r['median']:,.0f} DN", 23, 620)
        text(d, (x, 628), photo_meta(r), 18, 500, SECONDARY)
        text(
            d,
            (x, 670),
            f"Exposure {r['frame'].split('-')[-1]}  ·  256 × 256 photosites",
            15,
            450,
            SECONDARY,
        )
    else:
        d.rectangle((x, y, x + 255, y + 255), fill="#e7ebe5")
        text(
            d,
            (x + 18, y + 94),
            "Control moving" if mode == "moving" else "Camera port selected",
            21,
            610,
        )
        text(
            d,
            (x + 18, y + 139),
            "Between exposures" if mode == "moving" else "Next exposure follows",
            17,
            470,
            SECONDARY,
        )
        if mode != "moving":
            text(d, (x + 18, y + 164), "the iris adjustment.", 17, 470, SECONDARY)
        text(d, (x, 607), "Sensor readout at recorded stops", 17, 480, SECONDARY)


def command_frame(ev, i, picture, cad, request, key, mode):
    im = Image.new("RGB", SIZE, BG)
    d = ImageDraw.Draw(im)
    header(d)
    left = (36, 101, 804, 677)
    show_frame(im, picture, left)
    d.rectangle(left, outline=RULE)
    x = SENSOR_XY[0]
    axis = request["pod_axis"]
    pulses = request["arguments"]["pulses"]
    text(d, (x, 106), f"{axis}   /   {AXIS_NAMES[axis].upper()}", 15, 735, GREEN)
    for j, line in enumerate(TITLES[i]):
        text(d, (x - 2, 139 + 45 * j), line, 43, 630)
    text(d, (x, 243), f"{pulses:+d} motor pulses".replace("-", "−"), 23, 620, INK)
    if axis == "AX09":
        levels = [(0, -2), (-2, 2), (2, 0)][i - 2]

        def height(h):
            return "0" if h == 0 else f"{h:+d}".replace("-", "−")

        text(
            d,
            (1237, 249),
            f"{height(levels[0])}  →  {height(levels[1])} mm",
            17,
            550,
            SECONDARY,
            "rt",
        )
    d.line((x, 280, 1244, 280), fill=RULE)
    evidence_panel(im, ev, key, mode)
    text(d, (37, 686), VIEW_NAMES[i], 16, 550, SECONDARY)
    text(
        d, (804, 687), f"Sampled motion  ·  CAD frame {cad:,}", 15, 475, SECONDARY, "rt"
    )
    return im


def bridge(ev):
    im = Image.new("RGB", SIZE, BG)
    d = ImageDraw.Draw(im)
    header(d)
    text(d, (37, 107), "Selector return check", 41, 640)
    text(
        d,
        (39, 169),
        "Two further stops at the same 70.3% iris setting, before moving the condenser.",
        21,
        470,
        SECONDARY,
    )
    coords = {}
    for x, k in [(118, "ocular_return"), (728, "camera_return")]:
        r = ev.records[k]
        side = "Eyepieces selected" if k == "ocular_return" else "Camera port selected"
        text(d, (x, 233), side, 27, 610)
        ev.sensor(im, k, (x, 289))
        ev.scale(d, x + 274, 289)
        coords[k] = (x, 289)
        text(d, (x, 568), f"Median {r['median']:,.0f} DN", 23, 600)
        text(
            d,
            (x, 608),
            f"Exposure {r['frame'].split('-')[-1]}  ·  CAD stop {ev.exposure_frames[k]}",
            17,
            500,
            SECONDARY,
        )
    d.line((637, 223, 637, 636), fill=RULE)
    text(
        d,
        (39, 678),
        "Recorded simulated camera exposures  ·  Shared linear 12-bit scale",
        17,
        500,
        GREEN,
    )
    return im, coords


def load_shots(folder, log, ev):
    shots = read(folder / "shots.json")
    require(len(shots) == 5, "expected five true motion sequences")
    logtext = log.read_text(errors="replace") if log else None
    if logtext:
        require(
            str(R / "Linked-workstation.blend") in logtext,
            "render log does not identify the native model",
        )
    for i, row in enumerate(shots):
        start, end = STOP_PAIRS[i]
        frames = [round(start + (end - start) * j / 12) for j in range(13)]
        require(
            row["sequence"] == i
            and row["frames"] == frames
            and (row["initial"], row["final"]) == LABELS[i],
            "invalid CAD frame/stop mapping",
        )
        first, last = LABELS[i]
        require(
            ev.exposure_frames[first] == start - 8
            and ev.stops[end].get("exposure") == last,
            "motion and recorded exposure do not share their stops",
        )
        op = ev.moves[ev.stops[end]["operation_id"]]
        require(
            op["result"]["motor_permit"] is False and op["result"]["vm_off_mv"] == 0,
            "movement lacks released controller receipt",
        )
        photos = []
        for n in frames:
            file = folder / f"{i}-{n}.png"
            with Image.open(file) as im:
                require(
                    im.format == "PNG" and im.size == (720, 540),
                    "unexpected product frame",
                )
                im.verify()
            if logtext:
                require(
                    f"Saved: '{file}'" in logtext or f'Saved: "{file}"' in logtext,
                    "output absent from Blender render log",
                )
            with Image.open(file) as original:
                luma = np.asarray(original.convert("L"))
                visible = float(np.mean(luma > 16))
                spread = float(np.percentile(luma, 90) - np.percentile(luma, 10))
            require(
                visible > 0.30 and spread > 25,
                f"product camera obscured or unlit: {file.name}",
            )
            photos.append(
                dict(
                    name=file.name,
                    sha256=sha(file),
                    cad_frame=n,
                    illuminated_fraction=round(visible, 4),
                )
            )
        require(
            len({a["sha256"] for a in photos}) == 13, "duplicate frame in native move"
        )
        row.update(source_frames=photos, move=op)
    return shots


def edit(frames, output, ev, shots):
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        "1280x720",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-threads",
        "3",
        "-movflags",
        "+faststart",
        "-metadata",
        "title=TriAct | Optical controls",
        str(output),
    ]
    timeline = []
    evidence_checks = []
    cursor = 0
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as ff:

        def put(im, duration, kind, **meta):
            nonlocal cursor
            r = dict(first_frame=cursor, frame_count=duration, kind=kind, **meta)
            timeline.append(r)
            for k, point in meta.get("exposures", {}).items():
                evidence_checks.append((cursor + duration // 2, k, point))
            data = im.tobytes()
            for _ in range(duration):
                ff.stdin.write(data)
            cursor += duration

        put(cover(ev), 60, "workstation", cad_frame=350)
        for i, row in enumerate(shots):
            if i == 2:
                still, points = bridge(ev)
                put(still, 78, "selector_check", exposures=points)
            req = row["move"]
            source = row["source_frames"]
            initial, final = LABELS[i]

            def render_at(j, key, mode):
                frame = source[j]
                return command_frame(
                    ev,
                    i,
                    asset(frames / frame["name"]),
                    frame["cad_frame"],
                    req,
                    key,
                    mode,
                )

            put(
                render_at(0, initial, "initial"),
                28,
                "settled_start",
                sequence=i,
                cad_frame=source[0]["cad_frame"],
                exposures={initial: SENSOR_XY},
            )
            for j in range(1, 12):
                put(
                    render_at(j, None, "moving"),
                    FPS // SOURCE_FPS,
                    "motion",
                    sequence=i,
                    cad_frame=source[j]["cad_frame"],
                )
            put(
                render_at(12, final, "settled"),
                42,
                "settled_end",
                sequence=i,
                cad_frame=source[-1]["cad_frame"],
                exposures={final: SENSOR_XY} if final else {},
            )
        ff.stdin.close()
        require(ff.wait() == 0, "ffmpeg encode failed")
    return cursor, timeline, evidence_checks


def verify(film, ev, n, timeline, checks):
    info = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-count_frames",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(film),
            ]
        )
    )
    require(len(info["streams"]) == 1, "expected one silent video stream")
    v = info["streams"][0]
    require(
        (
            v["codec_name"],
            v["pix_fmt"],
            v["width"],
            v["height"],
            v["avg_frame_rate"],
            int(v["nb_read_frames"]),
        )
        == ("h264", "yuv420p", 1280, 720, f"{FPS}/1", n),
        "encoded stream mismatch",
    )
    require(
        abs(float(info["format"]["duration"]) - n / FPS) < 0.002, "duration mismatch"
    )
    representatives = [
        30,
        next(a["first_frame"] + 2 for a in timeline if a["kind"] == "motion"),
        next(
            a["first_frame"] + 15
            for a in timeline
            if a["kind"] == "settled_end" and a["sequence"] == 1
        ),
        next(a["first_frame"] + 20 for a in timeline if a["kind"] == "selector_check"),
        next(
            a["first_frame"] + 20
            for a in timeline
            if a["kind"] == "settled_end" and a["sequence"] == 2
        ),
        n - 21,
    ]
    take = sorted(set(representatives) | {a for a, _, _ in checks})
    results = []
    with TemporaryDirectory() as scratch:
        choice = "+".join(f"eq(n\\,{i})" for i in take)
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(film),
                "-vf",
                "select=" + choice,
                "-fps_mode",
                "vfr",
                "-threads",
                "1",
                str(Path(scratch) / "%03d.png"),
            ],
            check=True,
        )
        stills = {
            i: asset(Path(scratch) / f"{j:03d}.png") for j, i in enumerate(take, 1)
        }
        for i, k, (x, y) in checks:
            actual = np.asarray(
                stills[i].crop((x + 2, y + 2, x + 254, y + 254))
            ).astype(float)
            source = np.asarray(ev.images[k])[2:254, 2:254].astype(float)
            error = np.abs(actual - source)
            m = float(error.mean())
            p = float(np.percentile(error, 99))
            require(m < 1.65 and p <= 9, (i, k, m, p))
            results.append(
                dict(
                    movie_frame=i,
                    exposure=k,
                    mean_absolute_8bit_error=round(m, 4),
                    p99_absolute_8bit_error=round(p, 3),
                )
            )
        require(
            {c["exposure"] for c in results} == set(EXPOSURES),
            "one or more genuine exposures did not appear in the encoded film",
        )
        sheet = Image.new("RGB", (1280, 1080), PAPER)
        for j, i in enumerate(representatives):
            sheet.paste(
                stills[i].resize((640, 360), Image.Resampling.LANCZOS),
                ((j % 2) * 640, (j // 2) * 360),
            )
        sheet.save(film.with_name("Optical-film-frames.jpg"), quality=93, subsampling=0)
    return dict(
        codec=v["codec_name"],
        pixel_format=v["pix_fmt"],
        width=v["width"],
        height=v["height"],
        fps=FPS,
        frame_count=n,
        duration_seconds=n / FPS,
        displayed_exposure_checks=results,
        extracted_review_frames=representatives,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--frames", type=Path, required=True)
    ap.add_argument("--blender-log", type=Path)
    ap.add_argument("--output", type=Path, default=R / "Optical-controls.mp4")
    a = ap.parse_args()
    d = a.frames.resolve()
    o = a.output.resolve()
    o.parent.mkdir(parents=True, exist_ok=True)
    ev = Evidence()
    shots = load_shots(d, a.blender_log, ev)
    with TemporaryDirectory(dir=o.parent) as temp:
        dest = Path(temp) / o.name
        n, timeline, checks = edit(d, dest, ev, shots)
        status = verify(dest, ev, n, timeline, checks)
        receipt = dict(
            schema="triact.optical-controls-film/1",
            native_sha256=ev.native,
            operator_still_sha256=sha(R / "Linked-workstation.png"),
            optical_tour_sha256=ev.tour_sha,
            raw_archive_sha256=sha(ev.archive),
            timeline_sha256=sha(R / "Timeline.json"),
            shot_list_sha256=sha(d / "shots.json"),
            render_log_checked=bool(a.blender_log),
            render_log_sha256=sha(a.blender_log) if a.blender_log else None,
            evidence={
                k: dict(cad_stop=ev.exposure_frames[k], **ev.records[k])
                for k in EXPOSURES
            },
            native_samples_per_move=13,
            samples_presented_per_second=SOURCE_FPS,
            timing="Each ordered CAD sample is cut directly. Pause lengths and motion duration are for presentation.",
            sensor_display="Original 256×256 simulated uint16 planes on one fixed 0–4095 linear luminance scale. Only settled exposures are displayed; in-motion readings are empty.",
            shots=shots,
            edit=timeline,
            encoded=status,
            mp4_sha256=sha(dest),
        )
        cert = Path(temp) / "Optical-film.json"
        cert.write_text(json.dumps(receipt, indent=2) + "\n")
        dest.replace(o)
        for file in (cert, Path(temp) / "Optical-film-frames.jpg"):
            file.replace(o.parent / file.name)
    print(f"{o}  {n} frames  {n/FPS:.3f} s  {receipt['mp4_sha256']}")


if __name__ == "__main__":
    main()
