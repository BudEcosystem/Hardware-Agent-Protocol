"""Transfer a measured lateral site from a prior four-spindle GigE acquisition to the arm."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
import math
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter

from bead_volume import FIELDS
from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_layout import digest
from joint_mount_chd_native_spot import refine
from joint_mount_chd_site_focus import SiteInspection
from joint_mount_chd_site_enrollment import DEST, verified
from joint_mount_chd_strip_audit import read
from joint_mount_chd_tilt_bench import write_json

M = Path(__file__).resolve().parent
DONORS = M / "workcell/results/recorded-bead/adaptive-survey"
CASES = {
    "site-transfer-fw075": "fw075-gige-claude",
    "site-transfer-ac155": "ac155-gige-final-burst",
}
FILE = DEST / "transfer-enrollment.json"


def reference(donor):
    folder = DONORS / donor
    path = folder / "bead.json"
    r = read(path)
    calls = r["calls"]
    pair = calls[-1]["result"]
    assert (
        calls[-1]["name"] == "stream_frames"
        and len(pair) == 2
        and r["answer"]["frame_id"] == pair[-1]["frame_id"]
    )
    assert pair[1]["seq"] == pair[0]["seq"] + 1 and r["agent"] == "claude"
    idx = max(i for i, c in enumerate(calls) if c["name"] == "read_dials")
    assert all(
        c["result"]["knob"] == "light"
        for c in calls[idx + 1 :]
        if c["name"] == "turn_knob"
    )
    d = [calls[idx]["result"][k] for k in ("stage_x", "stage_y")]
    fits = []
    files = {}
    for f in pair:
        rel = "frames/" + f["frame_id"] + ".png"
        p = folder / rel
        assert digest(p) == f["sha256"]
        files[rel] = f["sha256"]
        raw = p.read_bytes()
        s = gaussian_filter(decoded(raw), 1)
        y, x = np.unravel_index(s.argmax(), s.shape)
        fit, _ = refine(raw, dict(status="located", x=int(x), y=int(y)))
        assert fit["status"] == "located"
        fits.append([fit["x"], fit["y"]])
    assert math.dist(*fits) < 0.75
    return dict(
        field=r["field"],
        donor=donor,
        files=files | {"bead.json": digest(path)},
        read_call=idx,
        shutter_xy=fits,
        mark=dict(xy=np.mean(fits, axis=0).tolist(), stage_deg=d),
        inputs={
            n: digest(FIELDS[r["field"]].folder / n)
            for n in ("source.json", "volume.npz")
        },
    )


def frozen():
    earlier = verified()
    return dict(
        cases={name: reference(donor) for name, donor in CASES.items()},
        controllers=earlier["controllers"],
        checkpoint=earlier["model"],
        mechanics=earlier["reference_mechanics"],
        acceptance=earlier["acceptance"],
        denominator="Both first attempts. Only lateral coordinates and XY dials from previous GigE exposures enter the controller.",
    )


async def run(name):
    spec = read(FILE)
    assert digest(FILE) == (DEST / "transfer-enrollment.sha256").read_text().strip()
    assert {k: v for k, v in spec.items() if k != "time"} == frozen()
    case = spec["cases"][name]
    folder, profile = await selected_inspection(
        case["field"],
        name,
        lambda _: partial(SiteInspection, site=case["mark"]),
        reference_field="zeiss-fs000",
    )
    write_json(folder / "site-profile.json", profile)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name", choices=["enroll", *CASES])
    name = cli.parse_args().name
    if name == "enroll":
        if FILE.exists():
            raise FileExistsError(FILE)
        write_json(FILE, dict(time=datetime.now(timezone.utc).isoformat(), **frozen()))
        (DEST / "transfer-enrollment.sha256").write_text(digest(FILE) + "\n")
    else:
        asyncio.run(run(name))
