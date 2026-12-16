"""Build a traceable digital worksheet with accurate, biased and uncertain gauge examples."""

from pathlib import Path
from os.path import relpath
import numpy as np

from joint_mount_chd_fractional_trial import FILE, OUT, ROOT, read, write_json
from joint_mount_chd_detector_bench import reduce_sheet


def make():
    spec = read(FILE)

    def paths(run, files):
        return [
            dict(file=relpath(ROOT / run / "frames" / (fid + ".png"), OUT), sha256=h)
            for fid, h in files.items()
        ]

    gallery = {k: paths(v["run"], v["files"]) for k, v in spec["gallery"].items()}
    trials = []
    for name, bias, uncertainty in (
        ("offset-bright", 0.0, 0.09),
        ("offset-dim", 0.4, 0.09),
        ("offset-bright-integer", 0.0, 0.4),
        ("offset-substitution", 0.0, 0.09),
        ("offset-beyond", 0.0, 0.09),
    ):
        case = spec["cases"][name]
        live = read(ROOT / name / "result.json")
        burst = next(c["result"] for c in live["calls"] if c["name"] == "stream_frames")
        gauge = (5.3 * np.array(case["installation_xy_px"]) + [bias, 0]).tolist()
        trials.append(
            dict(
                id=name,
                requested=case["field"],
                image_plane_displacement_xy_um=gauge,
                displacement_radial_bound_um=uncertainty,
                exposures=paths(name, {f["frame_id"]: f["sha256"] for f in burst}),
            )
        )
    sheet = dict(
        kind="synthetic",
        instrument="simulated Mono12 detector, example acA1300-60gm pitch",
        independent_reference="Injected fixture translation converted to image-plane micrometres; examples include an imposed gauge bias and expanded uncertainty",
        tolerance_px=0.05,
        pixel_pitch_xy_um=[5.3, 5.3],
        gallery=gallery,
        trials=trials,
    )
    path = OUT / "detector-worksheet.json"
    write_json(path, sheet)
    result = reduce_sheet(path)
    expected = [
        "within tolerance",
        "outside tolerance",
        "inconclusive",
        "field held",
        "field held",
    ]
    assert [r["status"] for r in result["trials"]] == expected
    write_json(OUT / "detector-worksheet-result.json", result)


if __name__ == "__main__":
    make()
