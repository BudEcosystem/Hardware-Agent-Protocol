"""Cross-check every compatible pair in the fixed registry against the Python rational converter."""
import json
import subprocess
from pathlib import Path

from bhms.protocol.errors import BhmsError
from bhms.protocol.units import UNITS, convert

VALUES = (-1000, -273.15, 0, 5e-324, 1e-309, 1e-7, .13, 1, 25, 32, 77, 98.6, 212, 1e24, 1e308)
COMPARE = """
import { convert } from "./sdk/typescript/dist/src/units.js";
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
for (const [input, from, to, expected] of JSON.parse(readFileSync(0, "utf8"))) {
    let actual;
    try { actual = convert(input, from, to); }
    catch (e) { actual = e.bhmsCode; }
    assert.equal(actual, expected, JSON.stringify({input, from, to, actual, expected}));
}
"""


def main():
    pairs = [(a, b) for a in UNITS for b in UNITS if UNITS[a].dimension == UNITS[b].dimension]
    cases = []
    for a, b in pairs:
        for value in VALUES:
            try:
                expected = convert(value, a, b)
            except BhmsError as exc:
                assert exc.bhms_code == "OUT_OF_RANGE"
                expected = exc.bhms_code
            cases.append([value, a, b, expected])
    subprocess.run(["node", "--input-type=module", "-e", COMPARE], cwd=Path(__file__).resolve().parents[3],
                   input=json.dumps(cases, allow_nan=False), text=True, check=True)
    print(f"{len(UNITS)} units, {len(pairs)} compatible pairs, {len(cases)} matching results")


if __name__ == "__main__":
    main()
