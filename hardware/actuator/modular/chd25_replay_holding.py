"""Rebuild and compare the holding analysis using an extracted TriAct simulator and the saved missions."""

import argparse
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    here = Path(__file__).resolve().parent
    parser.add_argument(
        "--bundle",
        type=Path,
        default=here.parents[1],
        help="directory containing six-axis-runtime and six-axis-runtime-results",
    )
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    captures = bundle / "six-axis-runtime-results"
    if not (captures / "qualification.json").is_file():
        parser.error("supply --bundle with the extracted build or simulator directory")
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "model"
        shutil.copytree(
            bundle / "six-axis-runtime",
            root,
            ignore=shutil.ignore_patterns(".venv", "__pycache__", "build"),
        )
        modular = root / "hardware/actuator/modular"
        shutil.copytree(here / "analysis-inputs", modular, dirs_exist_ok=True)
        (modular / "generated/post-mount/runtime-qualification").symlink_to(
            captures, target_is_directory=True
        )
        out = Path(tmp) / "replay"
        subprocess.run(
            [sys.executable, modular / "joint_mount_chd25_retention.py", out],
            check=True,
        )
        if (out / "pose-index.csv").read_bytes() != (
            here / "pose-index.csv"
        ).read_bytes():
            raise ValueError("Source pose references differ")
        expected = json.loads((here / "verification.json").read_bytes())
        actual = json.loads((out / "verification.json").read_bytes())
        for k in ("cases", "bare_tool_layout_sha256", "input_files", "unique_poses"):
            if expected[k] != actual[k]:
                raise ValueError(f"Mismatch for {k}")
        with np.load(here / "pose-loads.npz", allow_pickle=False) as saved, np.load(
            out / "pose-loads.npz", allow_pickle=False
        ) as new:
            if set(saved.files) != set(new.files):
                raise ValueError("Different load coefficient arrays")
            for key in saved:
                np.testing.assert_allclose(new[key], saved[key], rtol=1e-8, atol=1e-8)
        with (out / "axis-holding.csv").open() as fresh, (
            here / "axis-holding.csv"
        ).open() as original:
            for a, b in zip(
                csv.DictReader(fresh), csv.DictReader(original), strict=True
            ):
                if (a["axis"], a["mount"], a["axial_couple_limit_Nm"]) != (
                    b["axis"],
                    b["mount"],
                    b["axial_couple_limit_Nm"],
                ):
                    raise ValueError("Axis scenario mismatch")
                np.testing.assert_allclose(
                    float(a["holding_Nm"]), float(b["holding_Nm"]), atol=1e-7
                )
        print(
            f"Recomputed {actual['unique_poses']} distinct poses and all axis envelopes."
        )


if __name__ == "__main__":
    main()
