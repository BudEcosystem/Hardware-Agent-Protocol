"""Select a local pickup configuration without using camera data during timing probes."""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image

from pickup_evidence import SamAppearance


FRAME_LIMIT_S = 3.0
DEFAULT_REFRESH_S = FRAME_LIMIT_S - 0.5
# Leave some of the live deadline for queueing, JPEG decoding and scheduling.
PROBE_LIMIT_MS = FRAME_LIMIT_S * 1000 - 300


@dataclass(frozen=True)
class PickupProfile:
    name: str
    reference: int
    detection: int
    mask: int

    def wire(self) -> dict:
        return {"name": self.name, "referenceMaxSide": self.reference,
                "detectionMaxSide": self.detection, "maskSide": self.mask}


FULL = PickupProfile("full", 640, 640, 1024)
REDUCED = PickupProfile("reduced", 448, 384, 288)


def select_pickup_profile(
    detect: Callable, snapshot: Path, *, mask_factory: Callable = SamAppearance,
    clock: Callable[[], float] = time.perf_counter,
) -> tuple[PickupProfile | None, SamAppearance | None, list[dict]]:
    """Time both paths on CPU. No recording, labels, model downloads or threshold changes."""
    image = Image.new("RGB", (640, 360), (60, 60, 60))
    box = (80, 90, 160, 160)
    image.paste((230, 160, 30), box)
    trials = []
    for profile in (FULL, REDUCED):
        trial = {**profile.wire(), "fits": False}
        trials.append(trial)
        start = clock()
        detect(image, ["a door"], box_threshold=0.5, max_image_dim=profile.reference)
        reference_ms = 1000 * (clock() - start)
        trial["referenceMs"] = round(reference_ms, 1)
        if reference_ms >= PROBE_LIMIT_MS:
            continue
        start = clock()
        detect(image, ["a bag", "a sofa", "a door", "a person"],
               box_threshold=0.5, max_image_dim=profile.detection)
        detection_ms = 1000 * (clock() - start)
        trial["detectionMs"] = round(detection_ms, 1)
        if detection_ms >= PROBE_LIMIT_MS:
            continue
        masks = mask_factory(snapshot, "cpu", side=profile.mask)
        start = clock()
        # Always run both images, even if this synthetic patch gives an unusable mask.
        masks.sample(image, box)
        masks.sample(image, box)
        pair_ms = 1000 * (clock() - start)
        # A brief lift needs two separate detections even when both images
        # arrive together. This estimate excludes waiting behind an active job.
        two_frame_ms = round(2 * detection_ms + pair_ms, 1)
        trial.update({"maskPairMs": round(pair_ms, 1), "pickupMs": round(detection_ms + pair_ms, 1),
                      "twoFrameEstimateMs": two_frame_ms, "twoFrameOverBudget": two_frame_ms >= PROBE_LIMIT_MS})
        if detection_ms + pair_ms < PROBE_LIMIT_MS:
            # Start the periodic check while the prior observation can still
            # cover motion. Limit the nominal rate to 30 checks per minute.
            lead_ms = min(1000, round(detection_ms))
            trial["refreshAfterMs"] = min(round(DEFAULT_REFRESH_S * 1000), round(FRAME_LIMIT_S * 1000) - lead_ms)
            trial["fits"] = True
            return profile, masks, trials
        del masks
    return None, None, trials
