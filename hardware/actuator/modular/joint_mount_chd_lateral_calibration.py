"""Estimate the camera-to-stage translation matrix from fixed-focus exposures and measured dials."""

from hashlib import sha256
from pathlib import Path

import numpy as np
from PIL import Image

from stage_calibration import fit_stage, translation, reduce_sheet
import csv
from os.path import relpath
from joint_mount_chd_lateral_trial import DEST
from joint_mount_chd_strip_audit import ROOT, read
from joint_mount_chd_tilt_bench import write_json

TRAIN = ("revisit-ac180", "revisit-fs075", "return-fw075", "return-ac155")


def sample_pair(folder, before, after, rotate):
    pairs = []
    for group in (before, after):
        frames = []
        for f in group:
            p = folder / "frames" / (f["frame_id"] + ".png")
            if sha256(p.read_bytes()).hexdigest() != f["sha256"]:
                raise ValueError("frame digest changed")
            with Image.open(p) as im:
                a = np.asarray(im)
                frames.append(np.ascontiguousarray(np.rot90(a)) if rotate else a)
        pairs.append(frames)
    return translation(*pairs)


def samples(name, rotate=False, worksheet=None, split=None):
    folder = ROOT / name
    live = read(folder / "result.json")
    stream = [c for c in live["calls"] if c["name"] in ("turn_knob", "stream_frames")]
    pose = live["transmission"]["exposure_dials"]
    result = []
    for i, c in enumerate(stream):
        if c["name"] != "turn_knob" or c["args"]["knob"] not in ("stage_x", "stage_y"):
            continue
        assert stream[i - 1]["name"] == stream[i + 1]["name"] == "stream_frames"
        before, after = [stream[k]["result"] for k in (i - 1, i + 1)]
        p, q = [pose[b[-1]["frame_id"]] for b in (before, after)]
        assert all(abs(p[k] - q[k]) < 0.05 for k in ("focus", "light"))
        delta = [q[k] - p[k] for k in ("stage_x", "stage_y")]
        fit = sample_pair(folder, before, after, rotate)
        if worksheet is not None:
            for burst, position in ((before, p), (after, q)):
                row = dict(
                    group=f"{name}-{i}",
                    split=split,
                    x_deg=position["stage_x"],
                    y_deg=position["stage_y"],
                    focus_deg=position["focus"],
                    light_deg=position["light"],
                )
                for j, f in enumerate(burst, 1):
                    row[f"shutter{j}"] = relpath(
                        folder / "frames" / (f["frame_id"] + ".png"), DEST
                    )
                    row[f"sha{j}"] = f["sha256"]
                worksheet.append(row)
        result.append(
            dict(
                case=name,
                axis=c["args"]["knob"],
                dials_deg=delta,
                from_frame=before[-1]["frame_id"],
                to_frame=after[-1]["frame_id"],
                **fit,
            )
        )
    return result


def calibration(cases):
    sheet = []
    prior = [
        r for name in TRAIN for r in samples(name, worksheet=sheet, split="training")
    ]
    m = fit_stage(prior)
    fresh = [r for n in cases for r in samples(n, worksheet=sheet, split="validation")]
    # Adjacent closed-loop moves may legitimately share an endpoint burst. Keep
    # one chronological copy, merging consecutive groups that share that endpoint.
    compact = []
    for before, after in zip(sheet[::2], sheet[1::2], strict=True):
        if compact and all(
            compact[-1][f"sha{j}"] == before[f"sha{j}"] for j in (1, 2, 3)
        ):
            assert compact[-1]["split"] == before["split"]
            after = dict(after, group=compact[-1]["group"])
        else:
            compact.append(before)
        compact.append(after)
    path = DEST / "stage-worksheet.csv"
    with path.open("w", newline="") as out:
        w = csv.DictWriter(out, fieldnames=list(compact[0]))
        w.writeheader()
        w.writerows(compact)
    external = reduce_sheet(path)
    np.testing.assert_allclose(m, external["image_xy_px_per_stage_xy_deg"], atol=1e-12)
    rotated = fit_stage([r for n in TRAIN for r in samples(n, rotate=True)])
    rotation = np.array([[0, 1], [-1, 0]])
    other = [r for n in cases for r in samples(n, rotate=True)]
    for v in other:
        if "image_shift_px" in v:
            v["residual_px"] = float(
                np.linalg.norm(rotated @ v["dials_deg"] - v["image_shift_px"])
            )
    write_json(
        DEST / "rotated-camera.json",
        dict(
            image_xy_px_per_stage_xy_deg=rotated.tolist(),
            expected_from_sensor_rotation=(rotation @ m).tolist(),
            validation=other,
        ),
    )
    for row in [*prior, *fresh]:
        if "image_shift_px" not in row:
            continue
        row["residual_px"] = float(
            np.linalg.norm(m @ row["dials_deg"] - row["image_shift_px"])
        )
    r = dict(
        training=prior,
        validation=fresh,
        training_cases=TRAIN,
        validation_cases=cases,
        image_xy_px_per_stage_xy_deg=m.tolist(),
        stage_xy_deg_per_image_xy_px=np.linalg.inv(m).tolist(),
    )
    write_json(DEST / "stage-calibration.json", r)
    return r
