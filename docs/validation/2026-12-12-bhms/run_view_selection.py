"""Compare single and paired detector queries on labeled, generated room images. The detector sees pixels only."""

import argparse
import hashlib
import io
import json
from pathlib import Path

from PIL import Image

from gpu_vision_engine import GroundingDinoDetector
from pickup_survey import _assess, _locate, _queries
from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg
from vision_models import DINO, ModelStore, revisions


def rooms():
    # The first 22 conditions were used to investigate incorrect view choices.
    base = dict(sofa_present=True, door_closed=True, adult_present=True, bag_pos=(115, 225))
    for kind, changes in [
        ("present", {}), ("no-bag", {"bag_pos": None}), ("no-sofa", {"sofa_present": False}),
        ("no-door", {"door_closed": None}), ("open", {"door_closed": False}),
        ("no-person", {"adult_present": False}), ("off-support", {"bag_pos": (305, 225)}),
    ]:
        for pan in ([700, -480, 0, 100, 250, 400, 500, 600, 800, -60] if kind == "present" else [0, 700]):
            # At pan 100 the left end of the sofa is clipped, at -60 the door is clipped.
            label = pan == 0 and kind in {"present", "no-person", "open"}
            yield "development", kind, label, 85, {**base, **changes, "pan_deg": pan}

    # Additional conditions chosen after freezing the prompts and decision thresholds.
    for i, (light, pan, tilt, quality) in enumerate([
        (.55, 12, 0, 72), (.65, 5, 20, 81), (.77, -4, -30, 92),
        (.91, 15, -8, 70), (1.0, 9, -24, 88), (.42, 0, 25, 80),
    ]):
        variant = {**base, "ambient_light": light, "pan_deg": pan, "tilt_deg": tilt,
                   "adult_present": bool(i % 2), "adult_pos": (154, 177), "bag_pos": (90 + i * 5, 222),
                   "anomaly_box_present": i % 3 == 1, "mug_pos": (424 + i * 8, 230)}
        for kind, changes in [
            ("present", {}), ("open", {"door_closed": False}), ("no-bag", {"bag_pos": None}),
            ("no-sofa", {"sofa_present": False}), ("no-door", {"door_closed": None}),
            ("off-support", {"bag_pos": (371, 230)}), ("already-lifted", {"bag_pos": (100, 115)}),
            ("outside", {"pan_deg": 444 + 24 * i}),
        ]:
            yield "additional", kind, kind in {"present", "open"}, quality, {**variant, **changes}


def totals(samples, method):
    selected = [s for s in samples if s[method] == "candidate"]
    return {"eligible": sum(s["eligible"] for s in samples), "total": len(samples),
            "correctSelections": sum(s["eligible"] for s in selected),
            "falseSelections": sum(not s["eligible"] for s in selected),
            "missedViews": sum(s["eligible"] and s[method] != "candidate" for s in samples)}


def measure(models, output):
    detector = GroundingDinoDetector(store=ModelStore(models))
    detector.load_sync()
    prompts = ["a bag", "a sofa"]
    queries = _queries(prompts)
    records = []
    for group, name, eligible, quality, settings in rooms():
        jpeg, w, h, _ = render_sim_room_jpeg(SimSceneState(**settings), quality=quality)
        image = Image.open(io.BytesIO(jpeg)).convert("RGB")
        reports = [[d.wire() for d in detector.detect_sync(image, query, box_threshold=.50, text_threshold=.25)]
                   for query in queries]
        first, second = reports
        single = _locate(first, prompts, w, h)
        paired = _assess({"width": w, "height": h, "detectionsCount": len(first),
                          "detectionsJson": json.dumps(first), "comparisonJson": json.dumps(second)}, prompts)
        records.append({"group": group, "condition": name, "pan": settings["pan_deg"],
                        "light": settings.get("ambient_light", .85), "eligible": eligible,
                        "sha256": hashlib.sha256(jpeg).hexdigest(), "single": single if isinstance(single, str) else "candidate",
                        "paired": paired, "boxes": [[[d["label"], d["score"], *d["box"]] for d in batch] for batch in reports]})
    summary = {group: {method: totals([r for r in records if r["group"] == group], method)
                       for method in ("single", "paired")} for group in ("development", "additional")}
    print(summary)
    output.write_text(json.dumps({"model": DINO, "revision": revisions("detect")[DINO], "device": detector.device_used,
                                  "queries": queries, "summary": summary, "records": records}, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--models", type=Path, required=True)
    args = parser.parse_args()
    measure(args.models, args.report)
