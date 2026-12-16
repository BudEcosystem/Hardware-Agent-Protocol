"""Read back both STEP populations, check bodies and export placed meshes."""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(
    0, str(HERE.parents[1] / "workcell/direct_access/transmission/loaded_stop")
)
from drum_brake.run_permit.board_fit import verify

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("meshes", type=Path)
    root = parser.parse_args().meshes
    reports = {}
    for name, components in (
        ("field", {"J1", "R1", "R2", "R4"}),
        ("cabinet", {"J1", "R1", "R2", "R3", "R4", "R5"}),
    ):
        reports[name] = verify(
            root / name,
            step=HERE / (name + ".step"),
            expected=components,
            size=(39, 32),
            mount_centers=((3, -3), (36, -29)),
        )
    (HERE / "fit.json").write_text(json.dumps(reports, indent=2) + "\n")
