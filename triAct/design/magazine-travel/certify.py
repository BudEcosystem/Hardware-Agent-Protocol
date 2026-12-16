"""Recheck a saved workstation independently for each material configuration and index phase."""

import argparse
import concurrent.futures
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text())


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--blend", type=Path, required=True)
    p.add_argument("--blender", default="blender")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--jobs", type=int, default=2)
    args = p.parse_args()
    source = args.blend.resolve()
    baseline = hashlib.sha256(source.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="triact-magazine-") as temp:
        tmp = Path(temp)

        def run(slot):
            path = tmp / (f"slot-{slot}.json" if slot > 0 else f"checker-{slot}.json")
            script = HERE / (
                "travel.py" if slot > 0 else "index_check.py" if slot == 0 else "gate_check.py"
            )
            argv = [
                args.blender,
                "-t",
                "2",
                "-b",
                str(source),
                "--python-exit-code",
                "1",
                "-P",
                str(script),
                "--",
                "--out",
                str(path),
            ]
            if slot > 0:
                argv.extend(["--slot", str(slot)])
            proc = subprocess.run(argv, capture_output=True, text=True)
            if proc.returncode:
                raise RuntimeError(proc.stdout + proc.stderr)
            return read(path)

        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(7, args.jobs))) as ex:
            gate, index, *slots = ex.map(run, range(-1, 7))
    passed = not (
        index["intrusions"] or gate["intrusions"] or gate["service"].get("intrusions")
    ) and all(s["pass"] for s in slots)
    for s in [gate, index, *slots]:
        if s["source_sha256"] != baseline:
            raise RuntimeError("Geometry changed during verification")
    result = {
        "schema": "triact.magazine-travel/1",
        "source": source.name,
        "source_sha256": baseline,
        "pass": bool(passed),
        "park_frame": 164,
        "stage_center_mm": [0, -32, 156],
        "docked_center_mm": [-80, -144, 156],
        "pitch_mm": 7.5,
        "index": index,
        "slots": slots,
        "drive": index["drive"],
        "retainer": gate,
        "method": "Quarter-frame continuous relative displacement boxes for moving XY structure, exact Bezier convex-hull bounds for the carried payload, and ruled-edge swept solid plus reverse-ray/containment tests for the 37.5 mm vertical index. Thread phase is sampled separately. Boundary tolerance applies to the transfer screens.",
        "limits": "Rigid reference geometry. The park requires comb closed, all glass stowed and jaws open at X=-174, Y=-144. Actual sensing, grip, slot registration, stiffness, backlash and material retention require qualification.",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tempname = args.out.with_suffix(".pending")
    tempname.write_text(json.dumps(result, indent=2) + "\n")
    os.replace(tempname, args.out)
    print(
        f"{source.name}: six slots, {index['moving_parts']} moving index components, pass={passed}"
    )
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
