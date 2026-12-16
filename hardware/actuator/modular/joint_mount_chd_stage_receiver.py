"""Compare native ROI delivery modes on identical saved stage poses, stimuli and detector seeds."""

import argparse
import asyncio
import csv
import json
from pathlib import Path
import numpy as np

from joint_mount_chd_roboflex_trial import CASE, acceptance
from joint_mount_chd_shutter_coverage import OUT
from joint_mount_chd_shutter_worker import collect
from joint_mount_chd_stage_shutter import analyze


async def run(binaries, output, repeats):
    order_root = OUT / "stage-workorders"
    rows = []
    output.mkdir(parents=True, exist_ok=False)
    for attempt in range(repeats):
        for label, case in (("clean", "clean"), ("between", "stage-slip")):
            source = order_root / case / CASE / "stage-camera/camera-request.json"
            req = json.loads(source.read_bytes())
            modes = list(binaries)
            if (attempt + (label == "between")) % 2:
                modes.reverse()
            for mode in modes:
                folder = output / f"{attempt}-{label}-{mode}"
                folder.mkdir()
                await collect(
                    binaries[mode], folder, label, req["frames"], req["dials"]
                )
                capture = folder / "timed-focus/capture.json"
                data = json.loads(capture.read_bytes())
                result = analyze(capture.parent, req["frames"], req["dials"])
                latencies = [
                    (f["receive_us"] - f["render_end_us"]) / 1000
                    for f in data["frames"]
                ]
                rows.append(
                    dict(
                        attempt=attempt,
                        fixture=label,
                        receiver=mode,
                        frames=result["frames"],
                        largest_gap_ms=result["largest_gap_ms"],
                        p50_delivery_ms=np.median(latencies),
                        p95_delivery_ms=np.percentile(latencies, 95),
                        max_delivery_ms=max(latencies),
                        optical=result["state"],
                        accepted=result["accepted"],
                        capture_sha256=acceptance.digest(capture),
                    )
                )
    with (output / "receiver.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
    acceptance.save(
        output / "sources.json",
        dict(
            executables={k: acceptance.digest(v) for k, v in binaries.items()},
            repeats=repeats,
            native_source=acceptance.digest(
                Path(__file__).parent / "workcell/gige/loopback.c"
            ),
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("default", type=Path)
    p.add_argument("udp", type=Path)
    p.add_argument("--output", type=Path, default=OUT / "stage-receiver")
    p.add_argument("--repeats", type=int, default=4)
    a = p.parse_args()
    asyncio.run(run(dict(default=a.default, udp=a.udp), a.output, a.repeats))
