"""Exercise the optical displacement rule on archived bright and dim camera bursts."""

from collections import Counter
import csv
import json

import cv2
import numpy as np

from joint_mount_chd_field_motion import combined_state, register
from joint_mount_chd_roboflex import DEST
from joint_mount_chd_roboflex_trial import acceptance

OUT = DEST / "field-motion"
DATA = {
    "prior bright": DEST.parent / "installed/indexed-offset-bright",
    "prior dim": DEST.parent / "dim-selected-park/indexed-offset-dim",
    "HELU bright": DEST / "bright/indexed-offset-bright",
}


def replay():
    rows = []
    manifests = {}
    for name, folder in DATA.items():
        counts = Counter()
        manifests[name] = acceptance.digest(folder / "result.json")
        for burst in json.loads((folder / "result.json").read_bytes())["motion_bursts"]:
            knob = burst["knob"]
            shots = burst["observations"]

            def image(shot):
                f = shot["frame"]
                path = folder / "frames" / (f["frame_id"] + ".png")
                assert acceptance.digest(path) == f["sha256"]
                return cv2.imread(str(path), cv2.IMREAD_UNCHANGED)

            frames = list(map(image, shots))
            states = [
                combined_state(
                    (
                        register(frames[0], frame, knob)["state"],
                        register(frames[i], frame, knob)["state"],
                    )
                )
                for i, frame in enumerate(frames[1:])
            ]
            state = combined_state(states)
            counts[knob, "unaltered burst", "-", 0, state] += 1
            # Shutter four moves relative to the other shutters. Reflected border
            # pixels are outside the comparison area at the tested displacements.
            for axis in (0, 1):
                for delta in (-3, -2, -1, 1, 2, 3):
                    t = np.eye(2, 3, dtype=np.float32)
                    t[axis, -1] = delta
                    moved = cv2.warpAffine(
                        frames[3], t, (48, 48), borderMode=cv2.BORDER_REFLECT_101
                    )
                    state = combined_state(
                        (
                            register(frames[0], moved, knob)["state"],
                            register(frames[2], moved, knob)["state"],
                        )
                    )
                    counts[knob, "shifted shutter", "xy"[axis], delta, state] += 1
        rows.extend(
            dict(
                recording=name,
                knob=k,
                input=kind,
                axis=axis,
                shift_px=amount,
                state=state,
                count=n,
            )
            for (k, kind, axis, amount, state), n in sorted(counts.items())
        )
    OUT.mkdir(exist_ok=True)
    with (OUT / "digital-benchmark.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    acceptance.save(OUT / "benchmark-inputs.json", manifests)


if __name__ == "__main__":
    replay()
