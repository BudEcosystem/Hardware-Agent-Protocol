"""Stage the machine shop files, gauge templates and offline load replay in the arm build."""

import csv
import json
from pathlib import Path
import shutil
from chd25_dial_trace import COLUMNS

ROOT = Path(__file__).resolve().parent
POST = ROOT / "generated/post-mount"
DEST = POST / "chd-25/output-retention"


def stage_tools():
    fixture = DEST / "dial-torque-fixture"
    for src, target in (
        ("chd25-retention.md", DEST / "README.md"),
        ("chd25-dial-fixture.md", fixture / "README.md"),
        ("chd25_mount_tilt.py", DEST / "chd25_mount_tilt.py"),
        ("chd25_replay_holding.py", DEST / "chd25_replay_holding.py"),
        ("chd25_dial_trace.py", fixture / "chd25_dial_trace.py"),
    ):
        shutil.copyfile(ROOT / src, target)
    with (fixture / "trace-template.csv").open("w", newline="") as f:
        csv.writer(f).writerow(COLUMNS)
    (fixture / "trace-config-template.json").write_text(
        json.dumps(
            dict(
                station="",
                direction=1,
                instrument_left="",
                instrument_right="",
                shaft_reference="",
                tare_reference="",
                left_radius_mm=None,
                right_radius_mm=None,
                radius_error_mm=None,
                gauge_error_N=None,
                angle_error_deg=None,
                tare_Nm=None,
                tare_error_Nm=None,
                motion_threshold_deg=None,
            ),
            indent=2,
        )
        + "\n"
    )
    overlay = DEST / "analysis-inputs"
    for source in (
        ROOT / "joint_mount_chd25_retention.py",
        ROOT / "joint_mount_chd25_can_span_loads.py",
        ROOT / "joint_mount_chd25_fillet_loads.py",
        next((POST / "chd-20").rglob("roboflex-25469/clamp-properties.json")),
        POST / "chd-25/power-dress/can-grip-trial/motion-selected/grip-mass.json",
    ):
        target = overlay / source.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


if __name__ == "__main__":
    stage_tools()
