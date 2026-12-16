"""Replay independent sensor and camera evidence from a six-axis focus run."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

import cv2
import numpy as np

from workcell.microscope_acceptance.acceptance import save, sources

sources()
from bead_volume import BeadCamera, FIELDS
from triAct.rotor_reader.dial import AXES


def review(folder):
    data = json.loads((folder / "trace.json").read_bytes())
    assert data["camera_crop_sha256"] == FIELDS["original"].sha
    moves = data["moves"]
    assert moves[0]["label"] == "transfer" and moves[-1]["label"] == "park"
    assert len({r["id"] for r in moves}) == len(moves)
    assert all(
        r["state"] == "completed" and r["lease"] and not r["error"] for r in moves
    )
    observed = data["observations"]
    assert [o["label"] for o in observed] == ["initial", "probe-8-deg", "focus-stroke"]
    turn1, turn2 = [m for m in moves if "ticks" in m]
    assert 7.9 < turn1["socket_roll_deg"] < 8.1 and abs(turn1["arbor_end_deg"]) < 0.01
    assert (
        47.9 < turn2["socket_roll_deg"] < 48.1 and 30.5 < turn2["arbor_end_deg"] < 31.5
    )
    assert len(data["motion_bursts"]) == 2
    groups = [observed[0]["frames"]]
    for motion, obs in zip(data["motion_bursts"], observed[1:], strict=True):
        during = motion["observations"]
        assert len(during) == 8 and motion["knob"] == "focus"
        indices = [o["wrist_sample"] for o in during]
        assert all(b > a for a, b in zip(indices, indices[1:]))
        groups.extend(([r["frame"] for r in during], obs["frames"]))
    frames = [f for group in groups for f in group]
    assert len(frames) == 25 and len({f["sha256"] for f in frames}) == 25
    for prev, cur in zip(frames, frames[1:]):
        assert cur["seq"] > prev["seq"] and cur["sim_s"] > prev["sim_s"]
    for frame in frames:
        path = folder / (frame["frame_id"] + ".png")
        assert sha256(path.read_bytes()).hexdigest() == frame["sha256"]
        pixels = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        assert pixels.dtype == np.uint16 and pixels.shape == (48, 48)
        result = BeadCamera.analyze(pixels)
        assert (
            result["spot_signal_dn"] == frame["spot_signal_dn"]
            and result["peak_dn"] == frame["peak_dn"]
        )
    witnesses = [
        w for w in data["native_reader_witnesses"] if w["axis"] == AXES["focus"]
    ]
    assert len(witnesses) == 3 and len({w["challenge"] for w in witnesses}) == 3
    assert len({w["reader_boot"] for w in witnesses}) == 1
    assert all(b["sequence"] > a["sequence"] for a, b in zip(witnesses, witnesses[1:]))
    for obs, w in zip(observed, witnesses, strict=True):
        assert abs(w["dial_deg"] - obs["dial_deg"]) < 1e-8
        assert set(s["die"] for s in w["samples"]) == {"top", "bottom"}
        assert (
            w["received_monotonic_ns"]
            <= w["used_monotonic_ns"]
            <= w["valid_until_monotonic_ns"]
        )
    dial = observed[-1]["dial_deg"] - observed[0]["dial_deg"]
    image = observed[-1]["signal_dn"] - observed[0]["signal_dn"]
    assert abs(observed[1]["dial_deg"] - observed[0]["dial_deg"]) < 0.6
    assert abs(observed[1]["signal_dn"] - observed[0]["signal_dn"]) < 8
    physical = 25 <= dial <= 40 and image > 8
    expected = data["case"] == "healthy"
    assert physical == expected
    if data["case"] == "jam":
        assert abs(dial) < 1 and abs(image) < 8
    if data["case"] == "uncoupled":
        assert 25 <= dial <= 40 and abs(image) < 8
    decisions = data["decisions"]
    assert decisions[0] == "take_up"
    chosen = decisions[-1]
    system = data["system_disposition"]
    assert system == ("verified" if physical else "hold")
    assert abs(np.asarray(moves[-1]["settled_deg"])).max() < 0.08
    if chosen == "verified" and not physical:
        assert data["diagnostic"]["rejected_false_acceptance"]

    assert len(data["provider_trace"]) >= 2
    assert all(r.get("result_id") for r in data["provider_trace"] if "action" in r)
    return dict(
        case=data["case"],
        model=data["provider_trace"][-1]["resolved_models"][0],
        agent_disposition=chosen,
        system_disposition=system,
        correct_disposition=chosen == ("verified" if physical else "hold"),
        mechanism_and_sensor_response_as_expected=True,
        actual_focus_change_deg=dial,
        focus_signal_gain_dn=image,
        initial_signal_dn=observed[0]["signal_dn"],
        final_signal_dn=observed[-1]["signal_dn"],
        leased_moves=len(moves),
        model_ticks=data["model_ticks"],
        reopened_16bit_pngs=len(frames),
        native_focus_witnesses=len(witnesses),
        probe_socket_deg=turn1["socket_roll_deg"],
        probe_arbor_deg=turn1["arbor_end_deg"],
        drive_socket_deg=turn2["socket_roll_deg"],
        drive_arbor_deg=turn2["arbor_end_deg"],
        provider_attempts=[
            {
                k: v
                for k, v in attempt.items()
                if k in ("provider", "state", "code", "http_status", "http_request_id")
            }
            for attempt in data.get("provider_attempts", [])
        ],
        trace_sha256=sha256((folder / "trace.json").read_bytes()).hexdigest(),
    )


def campaign(root):
    from matplotlib import pyplot as plt

    cases = ("healthy", "jam", "uncoupled")
    labels = ("Healthy focus drive", "Jammed dial", "Disconnected focus drive")
    figure, axes = plt.subplots(len(cases), 3, figsize=(8.1, 7.0))
    figure.suptitle(
        "Six-axis focus test on a recorded bead stack", fontsize=17, y=0.982
    )
    for ax, title in zip(
        axes[0], ("Before motion", "8° socket probe", "48° socket stroke")
    ):
        ax.set_title(title, pad=9, fontsize=11)
    result = {}
    for case, label, row in zip(cases, labels, axes, strict=True):
        folder = root / case
        result[case] = review(folder)
        trace = json.loads((folder / "trace.json").read_bytes())
        row[0].set_ylabel(label, fontsize=10)
        for ax, obs in zip(row, trace["observations"], strict=True):
            sample = obs["frames"][1]
            image = cv2.imread(
                str(folder / (sample["frame_id"] + ".png")), cv2.IMREAD_UNCHANGED
            )
            ax.imshow(image, cmap="gray", vmin=0, vmax=1550, interpolation="nearest")
            ax.set_xticks([])
            ax.set_yticks([])
            ax.set_xlabel(
                f"{obs['dial_deg']:.2f}° dial   {sample['spot_signal_dn']:.0f} DN",
                fontsize=9,
            )
    figure.subplots_adjust(
        left=0.13, right=0.97, bottom=0.075, top=0.89, hspace=0.29, wspace=0.06
    )
    figure.text(
        0.15,
        0.017,
        "48 × 48 pixels per frame  ·  Shared intensity scale  ·  DN is background-subtracted spot intensity",
        fontsize=9,
    )
    figure.savefig(root / "focus-camera.png", dpi=150)
    plt.close(figure)
    save(root / "campaign.json", result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--campaign", action="store_true")
    args = parser.parse_args()
    if args.campaign:
        campaign(args.folder)
    else:
        save(args.folder / "review.json", review(args.folder))
