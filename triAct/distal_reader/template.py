"""Start a hardware registration using the released tag artwork and station names."""

import argparse
from importlib import import_module
from pathlib import Path
import numpy as np
from .commission import write_new


def hardware_template():
    geometry = import_module("triAct.design.distal-reader.geometry")
    profile = dict(
        format="triact.distal-reader/1", source="hardware", reader_uid=None, controls={}
    )
    for control, station in (("iris_pct", "iris"), ("beam_path", "beam")):
        site = geometry.SOURCES[station]
        basis = np.asarray([site["right"], site["down"]])
        offsets = geometry.SIDE / 2 * np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]])
        centres = np.asarray(site["centres"]) @ basis.T
        corners = {
            str(n): (centre + offsets).tolist()
            for i, (n, centre) in enumerate(zip(site["ids"], centres))
            if i != 2
        }
        origin = np.array([0.0, -32.0]) if station == "iris" else centres[2]
        direction = centres[2] - origin if station == "iris" else np.array([1.0, 0.0])
        names = ("normal_relief_mm", "in_plane_shift_mm", "camera_centre_error_mm")
        profile["controls"][control] = dict(
            mount_id=None,
            intrinsics=None,
            distortion=None,
            shape=[2448, 3264],
            roi_xywh=None,
            fixed_tags_mm=corners,
            moving_tag=site["ids"][2],
            origin_mm=origin.tolist(),
            zero_direction=(direction / np.linalg.norm(direction)).tolist(),
            radius_mm=float(np.linalg.norm(direction)) if station == "iris" else None,
            marker_side_mm=geometry.SIDE,
            border_model="half-height",
            projection_model="calibrated",
            minimum_side_px=None,
            reference_limit_mm=None,
            side_limit_mm=None,
            path_limit_mm=None,
            position_domain=None,
            usable_domain=None,
            check_positions=None,
            check_position_tolerance=None,
            maximum_usable_error=None,
            additional_error=None,
            burst_limit=None,
            mount_bounds=dict.fromkeys(names),
            mount_survey={
                "mount_id": None,
                "gauge_id": None,
                "conditions": None,
                "record_id": None,
                "gauge_error_mm": None,
                **{k: [] for k in names},
            },
            camera=dict(
                path=None,
                identity=None,
                gain=None,
                focus=None,
                exposure_100us=None,
                settle_ms=None,
                pipeline_ms=None,
                frame_interval=[1, 30],
                cadence_tolerance_us=None,
                processing_controls=None,
                helper_sha256=None,
            ),
        )
    return profile


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("output", type=Path)
    write_new(ap.parse_args().output, hardware_template())
