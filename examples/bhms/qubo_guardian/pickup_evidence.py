"""Room-specific door references and optional mask evidence for a proposed pickup."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

Box = tuple[float, float, float, float]
Pose = tuple[float, float]


def valid_box(box: Box, size: tuple[int, int]) -> bool:
    x, y, right, bottom = box
    return all(math.isfinite(v) for v in box) and 0 <= x < right <= size[0] and 0 <= y < bottom <= size[1]


@dataclass(frozen=True)
class View:
    size: tuple[int, int]
    pose: Pose
    box: Box
    patch: np.ndarray

    @classmethod
    def sample(cls, image: Image.Image, pose: Pose, box: Box) -> View:
        x, y, right, bottom = box
        if not valid_box(box, image.size) or min(right-x, bottom-y) < 16:
            raise ValueError("door is too small or outside the frame")
        # Ignore the boundary to tolerate a few pixels of detector jitter.
        dx, dy = (right-x)*0.1, (bottom-y)*0.1
        patch = image.crop((x+dx, y+dy, right-dx, bottom-dy)).resize((24, 40), Image.Resampling.BOX)
        return cls(image.size, pose, box, np.asarray(patch.convert("RGB"), dtype=np.float32) / 255)

    def distance(self, other: View) -> float:
        if self.pose != other.pose or self.size != other.size:
            return math.inf
        x, y, right, bottom = self.box
        extents = right-x, bottom-y, right-x, bottom-y
        if any(abs(a-b) > 0.1 * length for a, b, length in zip(self.box, other.box, extents, strict=True)):
            return math.inf
        return float(np.sqrt(np.mean((self.patch - other.patch) ** 2)))


class DoorReferences:
    """Two supervised observations from the same camera position. Never infer 'closed' by exclusion."""

    def __init__(self) -> None:
        self.views: dict[str, View] = {}

    @property
    def ready(self) -> bool:
        return len(self.views) == 2

    def record(self, state: str, view: View) -> None:
        if state not in {"closed", "open"}:
            raise ValueError("label the door as closed or open")
        other = self.views.get("open" if state == "closed" else "closed")
        if other is not None:
            separation = other.distance(view)
            if not math.isfinite(separation) or separation < 0.12:
                raise ValueError("open and closed views must be distinct and show the same door and camera pose")
        self.views[state] = view

    def classify(self, view: View) -> str:
        if not self.ready:
            return "unknown"
        distances = sorted((reference.distance(view), label) for label, reference in self.views.items())
        (nearest, label), (alternative, _) = distances
        if not math.isfinite(alternative) or nearest > 0.075 or nearest * 2 >= alternative:
            return "unknown"
        return label


@dataclass(frozen=True)
class Appearance:
    area: int
    median: np.ndarray
    mask_iou: float


class SamAppearance:
    """Compare two visible objects using SAM 2.1 masks. Similarity is not proof of identity."""

    def __init__(self, snapshot: Path, device: str, *, side: int = 1024):
        from transformers import Sam2Model, Sam2Processor

        self.device = device
        options = {}
        if side != 1024:
            from transformers import Sam2Config

            # The encoder, prompt coordinates and feature pyramid must use the
            # same image size. Keep the verified snapshot unchanged on disk.
            config = Sam2Config.from_pretrained(snapshot, local_files_only=True)
            config.image_size = config.prompt_encoder_config.image_size = side
            config.vision_config.backbone_config.image_size = [side, side]
            config.vision_config.backbone_feature_sizes = [[side // stride] * 2 for stride in (4, 8, 16)]
            options["config"] = config
        self.model = Sam2Model.from_pretrained(
            snapshot, local_files_only=True, use_safetensors=True, **options,
        ).to(device).eval()
        self.processor = Sam2Processor.from_pretrained(snapshot, local_files_only=True)
        if side != 1024:
            self.processor.target_size = side
            self.processor.image_processor.size = {"height": side, "width": side}
            self.processor.image_processor.mask_size = {"height": side // 4, "width": side // 4}
        # Pay kernel initialization before the first lift, outside the live-frame freshness deadline.
        probe = Image.new("RGB", (640, 360), (60, 60, 60))
        probe.paste((230, 160, 30), (80, 90, 160, 160))
        self.sample(probe, (80, 90, 160, 160))

    def sample(self, image: Image.Image, box: Box) -> Appearance | None:
        import torch

        if not valid_box(box, image.size):
            return None
        inputs = self.processor(images=image, input_boxes=[[list(box)]], return_tensors="pt").to(self.device)
        with torch.inference_mode():
            result = self.model(**inputs, multimask_output=False)
            masks = self.processor.post_process_masks(result.pred_masks.cpu(), inputs["original_sizes"])[0]
            mask = masks[0, 0].numpy().astype(bool)
            score = float(result.iou_scores[0, 0, 0])
        if not math.isfinite(score) or score < 0.7 or mask.shape != (image.height, image.width):
            return None
        area = int(mask.sum())
        x, y, right, bottom = map(round, box)
        if area < max(64, 0.15 * (right-x) * (bottom-y)) or mask[y:bottom, x:right].sum() < 0.8 * area:
            return None
        median = np.median(np.asarray(image)[mask], axis=0)
        return Appearance(area, median, score)

    def compare(self, before: Image.Image, old_box: Box, after: Image.Image, new_box: Box) -> dict | None:
        old = self.sample(before, old_box)
        new = self.sample(after, new_box)
        if old is None or new is None:
            return None
        ratio = new.area / old.area
        delta = float(np.max(np.abs(old.median - new.median)))
        if not 0.55 <= ratio <= 1.8 or delta > 35:
            return None
        return {"beforePixels": old.area, "afterPixels": new.area,
                "minPredictedMaskIoU": round(min(old.mask_iou, new.mask_iou), 3),
                "medianColorDifference": round(delta, 1)}
