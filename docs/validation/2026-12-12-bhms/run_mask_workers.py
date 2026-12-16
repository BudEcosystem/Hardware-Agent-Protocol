"""Time identical offline SAM comparisons on the setup thread and two fresh workers."""
import argparse
import io
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "examples/bhms/qubo_guardian"))
os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")


def experiment(args):
    import torch
    from PIL import Image
    from pickup_evidence import SamAppearance
    from qubo_stream_decoder import SimSceneState, render_sim_room_jpeg
    from vision_models import SAM, ModelStore, revisions

    def frame(y):
        scene = SimSceneState(sofa_present=True, door_closed=True, adult_present=y == 115, bag_pos=(115, y))
        return Image.open(io.BytesIO(render_sim_room_jpeg(scene)[0])).convert("RGB")

    # Isolated process. Recreate the old detector's global cuDNN setting when requested.
    torch.backends.cudnn.benchmark = args.benchmark
    snapshot = ModelStore(args.models).prepare("pickup", max_download_bytes=0)[SAM]
    before, after = frame(225), frame(115)
    start = time.monotonic()
    sam = SamAppearance(snapshot, "cuda")
    torch.cuda.synchronize()
    result = dict(model=revisions("pickup")[SAM], device=torch.cuda.get_device_name(), torch=torch.__version__,
                  benchmark=args.benchmark, setupMs=round(1000 * (time.monotonic() - start), 1), calls=[])

    def measure(label):
        t0 = time.monotonic()
        masks = sam.compare(before, (89, 189, 143, 247), after, (88, 80, 143, 138))
        torch.cuda.synchronize()
        assert masks and masks["minPredictedMaskIoU"] >= 0.7
        return dict(worker=label, ms=round(1000 * (time.monotonic() - t0), 1), masks=masks)

    with ThreadPoolExecutor(1) as first, ThreadPoolExecutor(1) as second:
        for label, pool in [("setup", None), ("first", first), ("first", first),
                            ("second", second), ("second", second), ("setup", None)]:
            row = pool.submit(measure, label).result() if pool else measure(label)
            result["calls"].append(row)
            print(args.benchmark, label, row["ms"], flush=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--models", type=Path, required=True)
    cli.add_argument("--benchmark", action="store_true")
    cli.add_argument("--report", type=Path, required=True)
    experiment(cli.parse_args())
