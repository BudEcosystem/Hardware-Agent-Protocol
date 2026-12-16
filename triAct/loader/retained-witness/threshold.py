"""Screen independently gauged raw optical rows. This produces no operational image."""

import argparse
import csv
import json
from pathlib import Path

from circuit import channels


def intervals(rows, uncertainty):
    if type(uncertainty) is not int or uncertainty < 1:
        raise ValueError("Supply a positive measured count uncertainty")
    keys = ("endpoint", "opposite", "forbidden")
    values = {name: {k: [] for k in keys} for name in channels}
    for row in rows:
        name, kind = row["channel"], row["fixture_state"]
        off, on = int(row["dark_adc"]), int(row["lit_adc"])
        if not (0 <= off <= 4095 and 100 <= on <= 4095):
            raise ValueError("Clipped or inadmissible raw receiver")
        values[name][kind].append(off - on)
    result = {}
    for name, groups in values.items():
        if any(len(v) < 2 for v in groups.values()):
            raise ValueError(
                f"{name} requires repeated independent measurements in all three states"
            )
        dark = max(40, max(groups["opposite"]) + uncertainty)
        lower = max(dark + 90, max(groups["forbidden"]) + uncertainty + 1)
        upper = min(groups["endpoint"]) - uncertainty
        result[name] = {
            "dark_max": dark,
            "bright_interval_counts": [lower, upper],
            "margin_counts": upper - lower,
            "separated": lower <= upper,
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations", type=Path)
    parser.add_argument("--uncertainty-counts", type=int, required=True)
    args = parser.parse_args()
    with args.observations.open() as f:
        result = intervals(csv.DictReader(f), args.uncertainty_counts)
    print(json.dumps(result, indent=2))
    if not all(v["separated"] for v in result.values()):
        raise SystemExit(1)
