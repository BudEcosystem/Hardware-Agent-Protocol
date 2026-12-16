"""Create an unenrolled physical registration. Supply actual survey values before use."""

from pathlib import Path
import argparse, json
from triAct.distal_reader.template import hardware_template


def template():
    station = next(iter(hardware_template()["controls"].values()))
    c = station["camera"]
    c["frame_interval"] = [1, 15]
    return dict(
        schema="triact.stage-datum/1",
        source="hardware",
        reader_uid=None,
        mount_id=None,
        shape=[2448, 3264],
        camera=c,
        side_mm=None,
        fixed_mm={i: None for i in ("11", "21", "37", "42")},
        carriage_mm={i: None for i in ("60", "78")},
        fixed_pixel_centers={i: None for i in ("11", "21", "37", "42")},
        intrinsic=None,
        distortion=None,
        min_side_px=None,
        max_fit_mm=None,
        max_holdout_mm=None,
        max_yaw_deg=None,
        camera_drift_px=None,
        radial_bound_mm=None,
        repeat_mm=None,
        read_bounds_mm=None,
        survey={
            k: None
            for k in (
                "gauge_id",
                "survey_id",
                "conditions",
                "datum_attachment",
                "residual_budget_basis",
                "gauge_error_mm",
                "between_points_mm",
                "installation_drift_mm",
                "grid_bounds_mm",
                "grid_tolerance_mm",
            )
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    with parser.parse_args().path.open("x") as out:
        json.dump(template(), out, indent=2)
