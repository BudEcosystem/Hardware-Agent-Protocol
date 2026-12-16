"""Apply the published CHD output count and torque ratings to the existing pickup geometry."""

from itertools import product
import json
import numpy as np

from joint_mount_motion import BUILD
from joint_mount_positioning import tool_points
from kit import Layout
from twin import Twin


def run():
    layout = Layout.read(BUILD / "layout.json")
    sim = Twin(layout, holding_force_radius_n=10)
    prior = json.loads((BUILD / "positioning/acceptance.json").read_bytes())
    assert layout.identity == prior["layout"]
    q = np.radians(
        [[0] * layout.axes] + [r["target_deg"] for r in prior["moves_detail"]]
    )
    step = 2 * np.pi / 65536
    actual = tool_points(layout, q)
    rounded = tool_points(layout, np.round(q / step) * step)
    corner_mm = max(
        np.linalg.norm(
            tool_points(layout, q + step / 2 * np.array(signs)) - actual, axis=1
        ).max()
        for signs in product((-1, 1), repeat=layout.axes)
    )
    bearings = []
    for pose in np.degrees(q):
        axial, radial, tilt, _ = sim.bearing_load_bounds(sim.state(pose))
        bearings.append(np.stack([axial, radial, tilt], axis=-1))
    rated = dict(
        zip(
            ("17-50", "17-100", "20-50", "20-100", "25-50", "25-100"),
            (24, 46, 34, 58, 65, 126),
            strict=True,
        )
    )
    stops = json.loads((BUILD / "dynamic-loads/acceptance.json").read_bytes())
    section = stops["applied_force_trials"]["controlled-180"]
    return dict(
        source="https://docs.nmotion.in/hardware/actuators/naxis-chd-actuators",
        layout=layout.identity,
        existing_healthy_stop_nm=section["maximum_motor_nm"],
        catalog_rated_nm=rated,
        output_count_deg=float(np.degrees(step)),
        work_point_mm=layout.work_point_mm,
        poses=len(q),
        largest_nearest_count_tool_error_mm=float(
            np.linalg.norm(rounded - actual, axis=1).max()
        ),
        largest_half_count_corner_mm=float(corner_mm),
        existing_bearing_axes_max_axial_n_radial_n_tilt_nm=np.max(
            bearings, axis=0
        ).tolist(),
    )


if __name__ == "__main__":
    result = run()
    (BUILD / "positioning/nmotion-screen.json").write_text(
        json.dumps(result, indent=2) + "\n"
    )
    print(json.dumps(result, indent=2))
