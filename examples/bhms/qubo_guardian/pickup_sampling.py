"""Bounded scheduling for learned pickup rules. Only the detector can confirm an observation."""
from __future__ import annotations

import threading
from collections import deque
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image

from pickup_evidence import Box, DoorReferences, Pose, View


class RefreshSuperseded(Exception):
    """A changed frame can use the previous, still valid resting observation."""


@contextmanager
def refresh_checkpoints(model: Any, interrupt: threading.Event):
    """Yield a redundant CPU refresh between layers, never partway through a kernel."""
    owner = threading.get_ident()

    def check(*_):
        if interrupt.is_set() and threading.get_ident() == owner:
            raise RefreshSuperseded

    check()
    with ExitStack() as hooks:
        # All hooks are local to this call and this detector. Other model
        # layouts can still finish without intermediate checkpoints.
        core = getattr(model, "model", None)
        for name in ("text_backbone", "backbone", "encoder", "decoder"):
            stage = getattr(core, name, None)
            if stage is None:
                continue
            for module in (stage, *getattr(stage, "layers", ())):
                hook = module.register_forward_pre_hook(check)
                hooks.callback(hook.remove)
        yield


def changed(image: Image.Image, baseline: Image.Image, box: Box) -> bool:
    """Prioritize a visible change in the last confirmed object's region, independent of its label."""
    if image.size != baseline.size:
        return False

    def patch(frame):
        return np.asarray(frame.crop(box).resize((16, 16), Image.Resampling.BOX), dtype=np.int16)

    difference = np.abs(patch(image) - patch(baseline)).max(axis=2)
    return bool(np.mean(difference >= 24) >= 0.15)


def quiet(image: Image.Image, previous: Image.Image) -> bool:
    """Skip redundant stationary-scene refreshes. Never use this test to assert a detection."""
    if image.size != previous.size:
        return False

    def thumbnail(frame):
        return np.asarray(frame.resize((96, 54), Image.Resampling.BOX), dtype=np.int16)

    return bool(np.max(np.abs(thumbnail(image) - thumbnail(previous))) < 12)


def closed_preview(door: DoorReferences, image: Image.Image, pose: Pose) -> bool:
    """A cheap veto on every incoming image, including those the detector cannot process."""
    if not door.ready:
        return False
    try:
        return door.classify(View.sample(image, pose, door.views["closed"].box)) == "closed"
    except ValueError:
        return False


@dataclass(frozen=True)
class Sample:
    jpeg: bytes
    meta: dict[str, Any]
    motion: bool
    acquired: float


class PickupWindow:
    """At most two adjacent changed samples and one latest frame, in camera order.

    If a return to rest separates two changes, never combine their frames
    to satisfy the repetitions required for a pickup.
    """

    def __init__(self) -> None:
        self.pending: deque[Sample] = deque()
        self.last_motion = False
        self.break_lift = False
        self.coalesced = 0
        self.selected = 0
        self.door_closed: bool | None = None

    def clear(self) -> None:
        self.clear_pending()
        self.last_motion = self.break_lift = False
        self.door_closed = None

    def offer(self, sample: Sample) -> None:
        if sample.motion:
            if not self.last_motion:
                # Start a new run. A previously selected image may still be in inference.
                self.clear_pending()
                self.break_lift = True
            while len(self.pending) >= 2:
                self.pending.popleft()
                self.coalesced += 1
        elif self.pending and not self.pending[-1].motion:
            self.pending.pop()
            self.coalesced += 1
        self.pending.append(sample)
        self.last_motion = sample.motion

    def clear_pending(self) -> None:
        self.coalesced += len(self.pending)
        self.pending.clear()

    def take(self, needed: int = 2) -> tuple[Sample, bool]:
        # A model call may have confirmed one or both observations while we
        # were receiving video. Always retain the newest frame for other rules.
        if not self.break_lift or not needed:
            keep = max(1, needed + int(not self.pending[-1].motion))
            while len(self.pending) > keep:
                self.pending.popleft()
                self.coalesced += 1
        sample = self.pending.popleft()
        reset = self.break_lift
        self.break_lift = False
        if sample.motion:
            self.selected += 1
        return sample, reset
