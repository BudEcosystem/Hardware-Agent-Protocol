"""Export coincident bearing loads and angles in the housing frame at a specified axial datum."""

import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from joint_mount_chd_bearing_loads import FOUND, ROOT, at_center, metrics
from joint_mount_chd_layout import digest


def export(axis, center, regime, file):
    report = json.loads((ROOT / "acceptance.json").read_text())
    history = ROOT / "bearing-history.npz"
    source = FOUND / "dynamic-reactions.json"
    if (
        axis not in (1, 2, 3, 4)
        or not np.isfinite(center)
        or regime not in ("recorded motion", "powered stop")
    ):
        raise ValueError(
            "choose a joint 1 through 4, finite local Z in mm and a recorded regime"
        )
    if (
        digest(history) != report["output_sha256"][history.name]
        or digest(source) != report["source_sha256"][source.name]
    ):
        raise ValueError("bearing history differs from its source evidence")
    cases = json.loads(source.read_text())["records"]
    with np.load(history, allow_pickle=False) as data:
        w = at_center(data["hinge_wrench"][:, axis - 1], center)
        values = metrics(w)
        angles = np.degrees(data["q_rad"][:, axis - 1])
        rpm = data["speed_rpm"][:, axis - 1]
        ids = data["case_index"]
    writer = csv.writer(file)
    writer.writerow(
        (
            "axis",
            "center_z_mm",
            "case_index",
            "operation",
            "phase",
            "trigger_tick",
            "delay_ms",
            "case_time_s",
            "angle_deg",
            "speed_rpm",
            "fx_n",
            "fy_n",
            "fz_n",
            "mx_nm",
            "my_nm",
            "mz_nm",
            "radial_n",
            "overturning_nm",
        )
    )
    count = 0
    for i, idx in enumerate(ids):
        case = cases[idx]
        if case["model"] != regime:
            continue
        key = case["case"]
        writer.writerow(
            [
                axis,
                center,
                idx,
                key["operation"],
                case["phase"],
                key.get("trigger", ""),
                key.get("delay_ms", ""),
                (i - case["offset"]) * report["dt_s"],
                angles[i],
                rpm[i],
                *w[i],
                values[i, 0],
                values[i, 3],
            ]
        )
        count += 1
    return count


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--axis", type=int, choices=(1, 2, 3, 4), required=True)
    p.add_argument(
        "--center-mm",
        type=float,
        required=True,
        help="Z from the primitive input face, positive towards the rotor",
    )
    p.add_argument(
        "--regime", choices=("recorded motion", "powered stop"), required=True
    )
    p.add_argument("output", type=Path)
    args = p.parse_args()
    with TemporaryDirectory(dir=args.output.parent) as folder:
        temporary = Path(folder) / "samples.csv"
        with temporary.open("w", newline="") as f:
            count = export(args.axis, args.center_mm, args.regime, f)
        temporary.replace(args.output)
    print(count, "samples exported")
