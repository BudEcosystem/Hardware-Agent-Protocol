"""Compare strict conformance results with the checked-in TypeScript gateway findings."""

import csv
import json
import sys
from collections import Counter
from pathlib import Path


def load(path: Path) -> dict[str, dict]:
    report = json.loads(path.read_text())
    if report.get("fatal"):
        raise ValueError(f"{path.name} did not run to completion")
    checks = {c["check"]: c for c in report["checks"]}
    if len(checks) != len(report["checks"]):
        raise ValueError(f"{path.name} repeats a check name")
    print(path.name, dict(Counter(c["status"] for c in checks.values())), report["summary"])
    return checks


def compare(stdio: Path, ws: Path, http: Path) -> int:
    with Path(__file__).with_name("typescript-gateway-checks.csv").open(newline="") as handle:
        expected = {row["check"]: row for row in csv.DictReader(handle)}
    bad = 0
    for column, path in (("stdio", stdio), ("websocket", ws), ("http", http)):
        actual = load(path)
        for name in sorted(actual.keys() | expected.keys()):
            status = actual.get(name, {}).get("status", "")
            if status != expected.get(name, {}).get(column) or status == "failed":
                print(column, name, status, actual.get(name, {}).get("message", "")[:300])
                bad += 1
    return int(bool(bad))


if __name__ == "__main__":
    raise SystemExit(compare(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])))
