"""Replay the camera evidence and electrical states in a split-condenser field run."""

import argparse
import csv
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import tempfile
from zipfile import ZipFile

import numpy as np

from triAct.console.optical_quality import (
    measure_target_quality,
    summarize_target_quality,
)
from triAct.console.field_optics import ranked_positions

BASE = Path(__file__).resolve().parent / "review/condenser-branch"


def field_evidence(archive, tmp, receipt, events, exposure_motion):
    """Recompute target contrast using the original pixels and actuator observations."""
    frames = {e["frame_id"]: e["sensor"] for e in events if e["kind"] == "frame"}
    images, measures, positions = {}, {}, []
    for sample in receipt["samples"]:
        fid = sample["frame_id"]
        raw = archive.read(f"frames/{fid}.raw")
        meta = frames[fid]
        assert sha256(raw).hexdigest() == meta["sha256"] == sample["sha256"]
        at_exposure = exposure_motion[meta["sha256"]]
        assert at_exposure["supplied_port"] == 0
        for control in ("iris_pulses", "condenser_pulses"):
            assert at_exposure[control] == sample[control]
        pixels = np.frombuffer(raw, dtype="<u2").reshape(meta["height"], meta["width"])
        npy = Path(tmp) / "sensor.npy"
        np.save(npy, pixels, allow_pickle=False)
        quality = measure_target_quality(npy, meta)
        assert quality["accepted"] and math.isclose(
            quality["score"], sample["quality"]["score"], abs_tol=1e-9
        )
        assert fid not in images
        images[fid] = pixels
        measures[sample["frame"]] = quality
    assert len(images) == 10 and receipt["objective"] == "10"
    assert len(exposure_motion) == len(images)
    assert (
        len(
            {
                tuple(sorted(e["stationary_pulses"].items()))
                for e in exposure_motion.values()
            }
        )
        == 1
    )
    selection = receipt["selected"]
    for pos in receipt["positions"] + [selection]:
        checks = [measures[name] for name in pos["frames"]]
        assessment = summarize_target_quality(checks)
        assert len(checks) == 2 and assessment["accepted"]
        assert math.isclose(
            assessment["score"], pos["assessment"]["score"], abs_tol=1e-9
        )
        if pos["phase"] != "confirmation":
            positions.append({**pos, "assessment": assessment})
    winner, _ = ranked_positions(positions)
    assert winner and all(
        winner[k] == selection[k] for k in ("iris_pulses", "condenser_pulses")
    )
    assert len({(p["iris_pulses"], p["condenser_pulses"]) for p in positions}) == 4
    return images, positions, selection


def replay(path, figure=None):
    with ZipFile(path) as archive, tempfile.TemporaryDirectory() as tmp:
        receipt = json.loads(archive.read("field.json"))
        exposure_motion = json.loads(archive.read("exposure-motion.json"))
        final = json.loads(archive.read("return.json"))
        events = [
            json.loads(line) for line in archive.read("events.jsonl").splitlines()
        ]
        rail_rows = csv.DictReader(io.StringIO(archive.read("supplies.csv").decode()))
        rails = [{k: int(v) for k, v in r.items()} for r in rail_rows]
        images, positions, selection = field_evidence(
            archive, tmp, receipt, events, exposure_motion
        )
        assert all(not r["glass"] or (r["held"] and not r["condenser"]) for r in rails)
        assert all(
            not r["aux_permit"]
            or (
                r["condenser"]
                and not r["held"]
                and not r["glass"]
                and not r["loader_action"]
            )
            for r in rails
        )
        assert all(
            not r["loader_action"] or (r["glass"] and not r["condenser"]) for r in rails
        )
        last = max(i for i, r in enumerate(rails) if r["aux_permit"])
        assert any(r["glass"] and r["loader_action"] for r in rails[last + 1 :])
        assert not any(
            rails[-1][k]
            for k in ("glass", "condenser", "aux_permit", "held", "loader_action")
        )
        stock = final["loader"]
        assert (
            stock["slots"][0] == receipt["slide"]
            and not stock["stage"]
            and not stock["uncertain"]
            and stock["revision"] == 2
        )
        assert stock["power"] == dict(
            topology="separate",
            glass_supply_ok=False,
            condenser_supply_ok=False,
            condenser_permit=False,
        )
        if figure:
            render(figure, positions, images, rails)
        return dict(
            scope="compiled native dock and independent synthetic ruled glass",
            native_exposures=len(images),
            confirmed_iris_setting=selection["iris_setting"],
            confirmed_condenser_setting=selection["condenser_setting"],
            positions=[
                dict(
                    iris=p["iris_setting"],
                    condenser=p["condenser_setting"],
                    score=p["assessment"]["score"],
                )
                for p in positions
            ],
            supply_transitions=len(rails),
            condenser_permit_intervals=sum(
                bool(row["aux_permit"]) and (i == 0 or not rails[i - 1]["aux_permit"])
                for i, row in enumerate(rails)
            ),
            final_shelf=1,
            final_ledger_revision=stock["revision"],
            archive_sha256=sha256(path.read_bytes()).hexdigest(),
        )


def render(path, positions, images, rails):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig = plt.figure(figsize=(9.4, 5.0), layout="constrained")
    grid = fig.add_gridspec(2, 4, height_ratios=[1, 0.68])
    for j, p in enumerate(positions):
        ax = fig.add_subplot(grid[0, j])
        fid = Path(p["frames"][0]).stem
        ax.imshow(
            images[fid], cmap="gray", vmin=650, vmax=3400, interpolation="nearest"
        )
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_title(
            f"Iris {p['iris_setting']}% · {p['condenser_setting']} mm", fontsize=11
        )
        ax.set_xlabel(f"Edge score {p['assessment']['score']:.3f}", fontsize=10)
    ax = fig.add_subplot(grid[1, :])
    times = [(r["ms"] - rails[0]["ms"]) / 1000 for r in rails]
    for i, (key, label, color) in enumerate(
        [
            ("glass", "Glass supply", "#a0522d"),
            ("condenser", "Condenser supply", "#2a7080"),
            ("aux_permit", "Condenser enable", "#245ba1"),
        ]
    ):
        y = [(2 - i) * 1.4 + 0.65 * r[key] for r in rails]
        ax.step(times, y, where="post", color=color, linewidth=1.7)
    ax.set_yticks(
        [3.1, 1.7, 0.30], ["Glass supply", "Condenser supply", "Condenser enable"]
    )
    ax.set_xlabel("Time in simulated run (s)")
    ax.set_xlim(0, times[-1] + 0.12)
    ax.spines[["right", "top", "left"]].set_visible(False)
    ax.tick_params(axis="y", length=0)
    fig.suptitle(
        "Illumination of a ruled reference during automated slide handling", fontsize=14
    )
    fig.savefig(path, dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    result = replay(
        BASE / "field-run.zip", BASE / "field-and-supplies.png" if args.record else None
    )
    proof = BASE / "field.json"
    if args.record:
        proof.write_text(json.dumps(result, indent=2) + "\n")
    else:
        assert json.loads(proof.read_text()) == result
    print(json.dumps(result, indent=2))
