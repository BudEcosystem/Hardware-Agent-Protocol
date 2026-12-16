"""Verify both real-agent inspections from stored receipts, camera pixels and shaft motion."""

import json
import numpy as np
from PIL import Image

from assembly_scan.scan_motion.carriage_camera_audit import inference_trace, microscope
from assembly_scan.scan_motion.carriage_camera_release import digest
from joint_mount_motion import BUILD
from motion_replay import verify
from optics import analyze


def run():
    out = BUILD / "positioning"
    batch = BUILD / "depth-check/commissioning"
    pin = (batch / "enrollment-pin.txt").read_text().strip()
    stations = json.loads((batch / "acquisition/fixture.json").read_bytes())["stations"]
    reports = {}
    for label in ("balanced", "focus-side-load"):
        folder = out / f"live-{label}" / "microscope"
        r = json.loads((folder / "result.json").read_bytes())
        rows = json.loads((folder.parent / "socket-observations.json").read_bytes())
        release = r["installation_evidence"]["multi_camera_scanner"]
        assert (
            r["passed"]
            and release["enrollment"] == pin
            and r["station_angles_deg"] == stations
        )
        assert inference_trace(r["trace"], r["model"]) and all(
            x["provider"] == "claude-code" for x in r["trace"]
        )
        still = [
            f for c in r["calls"] if c["name"] == "stream_frames" for f in c["result"]
        ]
        moving = [x["frame"] for b in r["motion_bursts"] for x in b["observations"]]
        assert len({f["frame_id"] for f in still + moving}) == len(still) + len(moving)
        assert min(f["sim_s"] for f in still + moving) * 1e6 > release["park_us"]
        assert r["answer"]["frame_id"] == still[-1]["frame_id"]
        for frame in still:
            image = folder / "frames" / (frame["frame_id"] + ".png")
            with Image.open(image) as im:
                observed = analyze(np.asarray(im, dtype=np.uint16))
            assert digest(image) == frame["sha256"] and all(
                frame[k] == v for k, v in observed.items()
            )
        assert verify(folder, r) == json.loads((folder / "replay.json").read_bytes())
        moves = r["arm_moves"]
        assert all(m["lease"] for m in moves)
        if label == "balanced":
            microscope(folder, pin, stations, recorded=False)
            assert all(x["admitted"] for x in rows) and r["answer"]["outcome"] == "done"
        else:
            last = moves[-1]
            assert last["state"] == "failed" and last["phase"] == "insert focus"
            assert all(m["state"] == "completed" for m in moves[:-1])
            assert (
                last["error"]["mayHaveActed"] is False
                and r["trace"][-1]["action"] == "hold"
            )
            assert r["answer"]["outcome"] == "unresolved" and not any(
                b["knob"] == "focus" for b in r["motion_bursts"]
            )
            assert all(x["admitted"] for x in rows[:-1]) and not rows[-1]["admitted"]
        reports[label] = dict(
            model=r["model"],
            decisions=len(r["trace"]),
            outcome=r["answer"]["outcome"],
            leased_operations=len(moves),
            still_images=len(still),
            moving_images=len(moving),
            maximum_admitted_lateral_mm=max(
                x["max_lateral_mm"] for x in rows if x["admitted"]
            ),
            max_lateral_mm=max(x["max_lateral_mm"] for x in rows),
            final_focus_deg=r["final_dials"]["focus"],
        )
    (out / "live-replay.json").write_text(json.dumps(reports, indent=2) + "\n")
    print(json.dumps(reports, indent=2))


if __name__ == "__main__":
    run()
