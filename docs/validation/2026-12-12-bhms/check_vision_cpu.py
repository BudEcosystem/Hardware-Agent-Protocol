"""Compare CPU decoder implementations on generated camera images, with no network access."""
import argparse
import csv
import io
import os
import statistics
import sys
import time
from pathlib import Path

from PIL import Image


def scenes():
    from qubo_stream_decoder import SimSceneState

    for door in (True, False):
        state = "closed" if door else "open"
        for mode, y, person in (("resting", 225, False), ("nearby", 225, True),
                                ("lift", 115, True), ("absent", None, True)):
            scene = SimSceneState(sofa_present=True, door_closed=door, adult_present=person,
                                  bag_pos=(115, y) if y else None)
            if mode == "resting":
                yield state + "-reference", scene, ["a door"], 448
            yield state + "-" + mode, scene, ["a bag", "a sofa", "a door", "a person"], 384
    for name, door, light in (("occlusion", None, .85), ("dim", True, .4)):
        scene = SimSceneState(sofa_present=True, door_closed=door, ambient_light=light,
                              adult_present=True, bag_pos=(115, 115))
        yield name, scene, ["a bag", "a sofa", "a door", "a person"], 384


def run(models, output):
    os.environ.update(CUDA_VISIBLE_DEVICES="", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    root = Path(__file__).resolve().parents[3]
    sys.path[:0] = [str(root / "sdk/python/src"), str(root / "examples/bhms/qubo_guardian")]
    from gpu_vision_engine import GroundingDinoDetector
    from qubo_stream_decoder import render_sim_room_jpeg
    from vision_models import ModelStore

    ref, fast = (GroundingDinoDetector(device="cpu", store=ModelStore(models)) for _ in range(2))
    ref.load_sync(optimize_cpu=False)
    fast.load_sync()
    assert ref.cpu_attention == "reference" and fast.cpu_attention == "sdpa"
    rows = []
    for index, (name, scene, prompts, side) in enumerate(scenes()):
        jpeg = render_sim_room_jpeg(scene)[0]
        with Image.open(io.BytesIO(jpeg)) as im:
            image = im.convert("RGB")
        results, elapsed = {}, {}
        for detector in ((ref, fast) if index % 2 == 0 else (fast, ref)):
            start = time.perf_counter()
            detections = detector.detect_sync(image, prompts, max_image_dim=side, box_threshold=.5)
            elapsed[detector] = round((time.perf_counter() - start) * 1000, 1)
            results[detector] = sorted(detections, key=lambda d: (d.label, d.box_xyxy))
        score_error, position_error = 0., 0.
        for a, b in zip(results[ref], results[fast], strict=True):
            assert a.label == b.label
            score_error = max(score_error, abs(a.score - b.score))
            position_error = max(position_error, *(abs(x-y) for x, y in zip(a.box_xyxy, b.box_xyxy, strict=True)))
        assert score_error < 1e-4 and position_error < .1
        rows.append([name, side, " | ".join(d.label for d in results[ref]), round(score_error, 8),
                     round(position_error, 6), elapsed[ref], elapsed[fast]])
        print(rows[-1], flush=True)
    with output.open("w", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["scene", "side", "labels", "max_score_delta", "max_pixel_delta", "reference_ms", "sdpa_ms"])
        writer.writerows(rows)
    print("Median milliseconds", [statistics.median(row[k] for row in rows) for k in (-2, -1)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.models, args.output)
