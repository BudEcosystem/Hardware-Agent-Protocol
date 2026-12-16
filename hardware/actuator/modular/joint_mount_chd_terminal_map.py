"""Check the isolated, de-energized eight-conductor end-to-end continuity map."""

import argparse
import csv
import json
from pathlib import Path
from joint_mount_chd_terminal_tray import DEST

LABELS = tuple(f"J{i}{p}" for i in range(1, 5) for p in ("+", "-"))


def read_map(rows):
    """Each observation is independently classified CLOSED or OPEN on a disconnected harness."""
    if not rows or tuple(rows[0]) != ("terminal", *LABELS):
        raise ValueError("expected eight labeled actuator-side endpoints")
    if len(rows) != 9 or [r[0] for r in rows[1:] if r] != list(LABELS):
        raise ValueError(
            "expected all eight labeled cabinet-side terminals in schedule order"
        )
    failures = []
    for i, row in enumerate(rows[1:]):
        if len(row) != 9:
            raise ValueError("missing continuity observation")
        for j, state in enumerate(row[1:]):
            expected = "CLOSED" if i == j else "OPEN"
            if state != expected:
                failures.append(
                    dict(
                        terminal=LABELS[i],
                        endpoint=LABELS[j],
                        expected=expected,
                        observed=state,
                    )
                )
    return dict(accepted=not failures, checks=64, discrepancies=failures)


def simulate():
    reference = [
        ["terminal", *LABELS],
        *[
            [label, *["CLOSED" if i == j else "OPEN" for j in range(8)]]
            for i, label in enumerate(LABELS)
        ],
    ]
    with (DEST / "continuity-observations.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(reference[0])
        writer.writerows([[label] + ["UNMEASURED"] * 8 for label in LABELS])
    cases = {}
    for case in (
        "nominal",
        "J2-polarity-reversed",
        "positive-feeds-crossed",
        "interbranch-short",
        "open-return",
        "unmeasured",
    ):
        rows = [r.copy() for r in reference]
        if case == "J2-polarity-reversed":
            rows[3][1:], rows[4][1:] = rows[4][1:], rows[3][1:]
        if case == "positive-feeds-crossed":
            rows[1][1:], rows[7][1:] = rows[7][1:], rows[1][1:]
        if case == "interbranch-short":
            rows[1][3] = rows[3][1] = "CLOSED"
        if case == "open-return":
            rows[8][8] = "OPEN"
        if case == "unmeasured":
            rows[2][1] = "UNMEASURED"
        cases[case] = read_map(rows)
        assert cases[case]["accepted"] == (case == "nominal")
    (DEST / "synthetic-continuity.json").write_text(json.dumps(cases, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("capture", nargs="?", type=Path)
    args = p.parse_args()
    if args.capture:
        with args.capture.open(newline="") as f:
            result = read_map(list(csv.reader(f)))
        print(json.dumps(result, indent=2))
        raise SystemExit(0 if result["accepted"] else 1)
    simulate()
