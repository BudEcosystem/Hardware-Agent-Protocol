"""Build and exercise a complete two-field laboratory worksheet with tagged synthetic evidence."""

from pathlib import Path
import numpy as np
from PIL import Image
from joint_mount_chd_fractional_trial import OUT, digest, write_json
from joint_mount_chd_detector_response import expected, capture
from joint_mount_chd_dither_library import PHASES
from joint_mount_chd_detector_bench import reduce_sheet


def run():
    dest = OUT / "measured-phases"
    images = dest / "frames"
    images.mkdir(exist_ok=True, parents=True)
    rng = np.random.default_rng(811302)

    def expose(label, offset, prefix):
        light = expected(label, offset, 0.55)
        entries = []
        for i in range(3):
            p = images / (prefix + "-" + str(i) + ".png")
            Image.fromarray(capture(light, rng, 16).astype("uint16")).save(p)
            entries.append(dict(file=str(p.relative_to(dest)), sha256=digest(p)))
        return entries

    pitch = 5.3
    gallery = {}
    for label in ("target", "neighbor"):
        gallery[label] = [
            dict(
                quarter_pixel_index_xy=[x, y],
                image_plane_displacement_xy_um=[pitch * x / 4, pitch * y / 4],
                displacement_radial_bound_um=0.035,
                exposures=expose(label, (x / 4, y / 4), f"{label}-phase-{x}-{y}"),
            )
            for x, y in PHASES
        ]
    trials = []
    for i, (label, required, offset, bias, bound) in enumerate(
        (
            ("target", "target", (0.41, -0.64), 0, 0.035),
            ("neighbor", "neighbor", (-0.72, 0.37), 0, 0.035),
            ("target", "target", (-0.41, 0.64), 0.45, 0.035),
            ("target", "target", (0.32, 0.43), 0, 0.32),
            ("target", "neighbor", (0.57, -0.18), 0, 0.035),
        )
    ):
        measured = (pitch * np.asarray(offset) + [bias, 0]).tolist()
        trials.append(
            dict(
                id=str(i),
                requested=required,
                image_plane_displacement_xy_um=measured,
                displacement_radial_bound_um=bound,
                exposures=expose(label, offset, f"check-{i}"),
            )
        )
    sheet = dict(
        kind="synthetic",
        method="measured phases",
        instrument="analytic pixel-area sensor; Gaussian sigma 0.55 px; 16 electrons/DN",
        independent_reference="synthetic independent gauge with declared radial bound",
        pixel_pitch_xy_um=[pitch, pitch],
        tolerance_px=0.05,
        gallery=gallery,
        trials=trials,
    )
    file = dest / "worksheet.json"
    write_json(file, sheet)
    result = reduce_sheet(file)
    assert [r["status"] for r in result["trials"]] == [
        "within tolerance",
        "within tolerance",
        "outside tolerance",
        "inconclusive",
        "field held",
    ]
    write_json(dest / "result.json", result)


if __name__ == "__main__":
    run()
