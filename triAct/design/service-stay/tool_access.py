"""Test a repeatable opposing two-pad turn on the compact metal service key."""

from pathlib import Path
import sys
import json
import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import verify as verify  # noqa: E402

h = verify.module("stay_pad", HERE.parent / "remote-linkage/hand_access.py")
h.RADIUS = 6.0
h.SPACING = 0.5
parts, _ = verify.c.gather()
field = h.ObstacleField(parts, 0.0)


def try_grip(m, x, angle, from_y, tilt, sides=(0, 180)):
    radial = np.cos(np.radians(tilt))
    axial = -np.sin(np.radians(tilt))
    # Sample both pull directions and the middle of the released travel. The
    # ≤0.5 mm sample net spans approach, turn and the entire screw withdrawal
    # up to thread release. margin() covers 0.25; subtract another 0.25 for
    # unsampled axial distance between planes.
    limits = []
    for side in sides:
        arcs = np.radians(np.linspace(angle + side, angle + side + 20, 9))
        ca = np.cos(arcs)
        sa = np.sin(arcs)
        for y in np.linspace(from_y, from_y - 4.40, 10):
            middle = np.column_stack(
                (x + 10.8 * ca, np.repeat(y, len(arcs)), 24 + 10.8 * sa)
            )
            for local in (
                middle,
                h.line(
                    middle[0] + 16 * np.array([radial * ca[0], axial, radial * sa[0]]),
                    middle[0],
                ),
                h.line(
                    middle[-1],
                    middle[-1]
                    + 16 * np.array([radial * ca[-1], axial, radial * sa[-1]]),
                ),
            ):
                gap, _ = field.margin(h.transform(local, m), set())
                gap -= 0.25
                if gap <= 0:
                    return None
                limits.append(gap)
    return min(limits)


result = {}
for n, (_, m) in verify.c.stationdata().items():
    if n == "Condenser height":
        continue
    result[n] = {}
    for x in (-6.65, 6.65):
        for from_y, tilt in (
            (-35.25, 0),
            (-37.25, 35),
            (-37.25, 70),
            (-36.75, 90),
            (-33.25, 60),
            (-37.85, 10),
        ):
            for angle in range(0, 180, 5):
                gap = try_grip(m, x, angle, from_y, tilt)
                if gap is not None:
                    break
            if gap is not None:
                break
        result[n][str(x)] = (
            {
                "start_deg": angle,
                "Y_contact_mm": from_y,
                "approach_angle_out_of_radius_deg": tilt,
                "clearance_lower_mm": round(gap, 4),
            }
            if gap is not None
            else None
        )
        if gap is None:
            # Independently place each finger along the grip. Both outward
            # approaches diverge, and even the 150-degree chord is >20 mm
            # between pad centres throughout the 20-degree turn.
            cache = {}

            def finger(deg):
                deg = deg % 360
                if deg not in cache:
                    cache[deg] = None
                    for y, direction in (
                        (-37.5, 75),
                        (-33.15, 45),
                        (-37.8, 20),
                        (-36.3, 90),
                        (-33.35, 0),
                        (-35.5, 40),
                    ):
                        g = try_grip(m, x, deg, y, direction, sides=(0,))
                        if g is not None:
                            cache[deg] = (deg, y, direction, g)
                            break
                return cache[deg]

            for deg in range(0, 360, 10):
                first = finger(deg)
                if first is None:
                    continue
                for phase in (180, 170, 160, 150):
                    second = finger(deg + phase)
                    if second is not None:
                        result[n][str(x)] = {
                            "independent_pad_start_angle_Y_and_approach": [
                                list(first[:3]),
                                list(second[:3]),
                            ],
                            "clearance_lower_mm": round(min(first[-1], second[-1]), 4),
                        }
                        break
                if result[n][str(x)]:
                    break
    print(n, result[n], flush=True)
(HERE / "review/tool-grip.json").write_text(
    json.dumps(
        dict(
            native_sha256=verify.sha(Path(bpy.data.filepath)),
            pad_radius_mm=6,
            turn_per_regrip_deg=20,
            approach_mm=16,
            thread_release_mm=4.4,
            assessed_pose=bpy.context.scene.frame_current,
            station_and_screw=result,
        ),
        indent=2,
    )
    + "\n"
)
