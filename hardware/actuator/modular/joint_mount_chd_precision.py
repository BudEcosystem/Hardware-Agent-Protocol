"""Project both adapter compliance matrices through the actual arm arrangements."""

from hashlib import sha256
import json
from pathlib import Path
import numpy as np
from kit import Layout, transform

BASE = Path(__file__).resolve().parent / "generated/post-mount"
OUT = BASE / "chd-20"


def matrix(folder, part):
    data = json.loads((folder / (part + "-fea.json")).read_bytes())
    assert (
        data["step_sha256"]
        == sha256((folder / (part + ".step")).read_bytes()).hexdigest()
    )
    return np.array(data["results"][-1]["compliance"])


def project(frame, point, compliance):
    # D maps a world point force to the local force and moment at the FE datum.
    R = frame[:3, :3]
    lever = point - frame[:3, 3]
    D = np.vstack((R.T, R.T @ np.cross(lever, np.eye(3)).T))
    return D.T @ compliance @ D


def run():
    layout = Layout.read(BASE / "layout.json")
    targets = json.loads((OUT / "static-loads.json").read_bytes())["cases"]
    reference = matrix(OUT / "flat-carrier-reference", "stator-carrier")
    current = matrix(OUT, "stator-carrier")
    hub = matrix(OUT, "rotor-adapter")
    rows = []
    for q in targets:
        frames, tcp = layout.frames(q["target_deg"])
        for z in (25, 50):
            tip = tcp[:3, 3] + z * tcp[:3, 2]
            flat = np.zeros((3, 3))
            rib = np.zeros((3, 3))
            hubs = np.zeros((3, 3))
            angles = iter(q["target_deg"])
            for (kind, _), frame in zip(layout.modules, frames, strict=True):
                if kind != "joint":
                    continue
                seat = frame @ transform(z=132)
                output = frame @ transform(z=160, roll_z=next(angles))
                flat += project(seat, tip, reference)
                rib += project(seat, tip, current)
                hubs += project(output, tip, hub)
            U = tcp[:3, :2]
            rows.append(
                dict(
                    target_deg=q["target_deg"],
                    work_point_mm=z,
                    flat_mm_10n=float(10 * np.linalg.eigvalsh(flat + hubs).max()),
                    ribbed_mm_10n=float(10 * np.linalg.eigvalsh(rib + hubs).max()),
                    ribbed_lateral_mm_for_transverse_10n=float(
                        10 * np.linalg.eigvalsh(U.T @ (rib + hubs) @ U).max()
                    ),
                )
            )
    summary = {k: max(row[k] for row in rows) for k in rows[0] if "10n" in k}
    assert summary["ribbed_mm_10n"] < summary["flat_mm_10n"]
    (OUT / "adapter-precision.json").write_text(
        json.dumps(dict(envelope=summary, cases=rows), indent=2) + "\n"
    )
    print(summary)


if __name__ == "__main__":
    run()
