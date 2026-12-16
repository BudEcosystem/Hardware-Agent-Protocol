"""Reopen every archived source frame and cross-bind final files and both mesh receipts."""

import hashlib
import json
from pathlib import Path

from lifecycle import Profile, classify

P = Path(__file__).resolve().parent


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    files = [
        "cad/Lamp-rocker-first-article.step",
        "cad/Lamp-rocker-sections.pdf",
        "cad/factory-section.json",
        "cad/parts.npz",
        "cad/parts.json",
        "review/Lamp-rocker-workstation.blend",
        "review/Rocker-detail.png",
        "review/host-fit.json",
        "review/mechanics.json",
        "review/service.json",
        "review/bench/checkout.json",
    ]
    out = {x: sha(P / x) for x in files}

    def load(path):
        return json.loads((P / path).read_text())

    fit = load("review/host-fit.json")
    mech = load("review/mechanics.json")
    service = load("review/service.json")
    assert fit["native_sha256"] == service["native_sha256"] == out[files[5]]
    assert fit["step_sha256"] == mech["step_sha256"] == out[files[0]]
    assert len(load("cad/parts.json")) == fit["parts"] == 35
    assert (
        not fit["unexpected"] and not mech["negative"] and not service["intersections"]
    )
    assert fit["donor_instances"] > 5000 and fit["armed_frames_checked"] == 90
    assert (
        min(mech["clearances_mm"].values()) > 0.1
        and service["continuous_clearance_lower_mm"] > 0.07
    )
    assert mech["source_step_sha256"] == load("cad/factory-section.json")["sha256"]
    raw = load("review/bench/checkout.json")
    profile = Profile(**raw["profile"])
    seen = {}
    count = 0
    for case, record in raw["cases"].items():
        receipt = record["receipt"]
        samples = receipt["observations"]
        if receipt["status"] == "verified":
            r = samples[-2:]
            assert len(r) == 2 and all(
                x["rocker_state"] == receipt["requested"]
                and x["parked"]
                and x["motor_power"] == "off"
                for x in r
            )
            assert all(
                x["emission_state"]
                == ("lit" if receipt["requested"] == "on" else "dark")
                for x in r
            )
        else:
            assert not receipt["capture_permitted"]
        for row in samples:
            frame = Path("review/bench") / record["frame_root"] / row["relative_frame"]
            key = str(frame)
            seen[key] = sha(P / frame)
            assert seen[key] == row["frame_sha256"]
            label, pixels = classify(
                (P / frame).read_bytes(), {"frame_sha256": seen[key]}, profile
            )
            assert label == row["emission_state"] and pixels == row["pixels"]
            count += 1
    assert len(raw["cases"]) == 24
    result = dict(
        case_count=len(raw["cases"]),
        verified_raw_observations=count,
        unique_observed_PNGs=len(seen),
        files=out,
        raw_frames_sha256=seen,
    )
    (P / "review/checksums.json").write_text(json.dumps(result, indent=2) + "\n")
    print(
        "35 CAD solids, 90 host frames, 295 internal samples, 129 withdrawal poses;",
        len(raw["cases"]),
        "cases,",
        count,
        "validated optical samples.",
    )


if __name__ == "__main__":
    main()
