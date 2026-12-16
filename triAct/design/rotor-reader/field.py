"""Free-space calculation of the Hall-circle signal from four rectangular magnets.
Closed-form charged-face solid angles; no steel, PM motor, sensor transfer or calibration claim.
"""

from pathlib import Path
from itertools import product
import json, numpy as np

P = Path(__file__).resolve().parent
A = np.deg2rad(np.arange(0, 360, 0.25))


def omega(x, y, z, side):
    out = np.zeros_like(x)
    r = side / 2
    for i, j in product((-1, 1), repeat=2):
        dx = x - i * r
        dy = y - j * r
        out += i * j * np.arctan(dx * dy / (z * np.sqrt(dx * dx + dy * dy + z * z)))
    return out


def calc(gap, e=(0, 0), case="four", a=A, br=1.30):
    B = []
    for axis in np.arange(4) * np.pi / 2:
        x = e[0] + np.cos(axis)
        y = e[1] + np.sin(axis)
        dx = x * np.cos(a) + y * np.sin(a)
        dy = -x * np.sin(a) + y * np.cos(a)
        b = np.zeros_like(a)
        sy = 1.5875
        for i, j in product((-1, 1), repeat=2):
            if case == "two" and i * j == -1:
                continue
            if case == "missing" and i == j == 1:
                continue
            flip = -1 if case == "reversed" and i == j == 1 else 1
            xx = dx - i * 2.30 * np.cos(np.deg2rad(33))
            yy = dy - j * 2.30 * np.sin(np.deg2rad(33))
            b += (
                flip
                * i
                * br
                / (4 * np.pi)
                * (omega(xx, yy, -gap - sy, sy) - omega(xx, yy, -gap, sy))
            )
        B.append(b)
    b = np.array(B)
    c = (b[0] - b[2]) / 2
    s = (b[1] - b[3]) / 2
    inferred = np.unwrap(np.arctan2(s, c))
    err = inferred - a
    err -= np.mean(err)
    ampl = np.hypot(c, s) * 1000
    return ampl, np.rad2deg(err), np.rad2deg(inferred - inferred[0])


def main():
    planes = {}
    for name, z in [("lower", 19.533), ("upper", 19.881)]:
        gap = 20.91 - z
        M, er, ang = calc(gap)
        assert np.diff(ang).min() > 0 and M.min() > 30 and M.max() < 90
        cases = []
        for dz, ex, ey in product((-0.12, 0.12), (-0.12, 0.12), (-0.12, 0.12)):
            amp, ee, phase = calc(gap + dz, (ex, ey))
            cases.append(
                {
                    "gap_mm": gap + dz,
                    "XY_offset_mm": [ex, ey],
                    "magnitude_minmax_mT": [amp.min(), amp.max()],
                    "maximum_change_from_nominal_error_deg": np.abs(ee - er).max(),
                }
            )
        planes[name] = {
            "sensitive_plane_nominal_z_mm": z,
            "face_to_die_mm": gap,
            "differential_peak_magnitude_minmax_mT": [M.min(), M.max()],
            "max_uncalibrated_geometry_error_deg": np.abs(er).max(),
            "minimum_angular_slope_deg_per_deg": np.diff(ang).min() / 0.25,
            "static_offset_examples": cases,
        }
    losses = {}
    for key in ("two", "reversed", "missing"):
        amp, err, ang = calc(1.20, case=key)
        losses[key] = {
            "magnitude_mT": [amp.min(), amp.max()],
            "max_raw_angular_error_deg": np.abs(err).max(),
            "minimum_slope": np.diff(ang).min() / 0.25,
        }
    # At uniform stator/target common angular slip both reading channels rotate
    # together. This undetectable common offset mandates mechanical proof and
    # direct external-angle commissioning through the phase window.
    res = {
        "model": "four 1/16-inch N42 cubes; 1.30T nominal, captured at R2.30 and ±33°; ring radius 1.00; 0.25° grid; differential four-Hall surrogate",
        "planes": planes,
        "negative_controls": losses,
        "undetectable_common_reference_shift_deg": 1.4,
        "step_deg": 2.25,
        "maximum_total_uncertainty_for_nonempty_bin_deg": 1.125,
        "actual_unit_qualified": False,
        "limits": "Steel shaft, pinion, motor structure and magnets, local saturation and field gradients, hysteresis/coast and actual sensor IC transfer are absent. Adverse cases are examples, not an assured field profile. Scope measured current/current-off/error at bench.",
    }
    (P / "review/field.json").write_text(json.dumps(res, indent=2) + "\n")


if __name__ == "__main__":
    main()
