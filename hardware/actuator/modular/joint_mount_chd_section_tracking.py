"""Recover a drifting optical section by translating the stage by whole detector pixels."""

import math
from statistics import median

import numpy as np

from bead_volume import CENTER, SCALE
from joint_mount_chd_lateral import patch
from joint_mount_chd_layout import digest
from joint_mount_chd_parked_gate import ParkedRegisteredInspection
from joint_mount_chd_tilt_bench import write_json
from rack_bead_focus import Inconclusive

AXES = ("stage_x", "stage_y")


def features(burst):
    peaks = [f["peak_dn"] for f in burst]
    centers = np.array([f["bead_center_px"] for f in burst], dtype=float)
    if (
        len(peaks) != 3
        or min(peaks) < 8
        or max(peaks) >= 4090
        or centers.shape != (3, 2)
        or not np.isfinite(centers).all()
    ):
        raise Inconclusive("invalid optical section")
    middle = np.median(centers, axis=0)
    if np.max(np.linalg.norm(centers - middle, axis=1)) > 0.35:
        raise Inconclusive("unstable optical section")
    return middle, float(median(peaks))


def centered(burst):
    return all(math.dist(f["bead_center_px"], [CENTER, CENTER]) <= 2.5 for f in burst)


def shift_for(burst, repeat):
    pos, peak = features(burst)
    again, other = features(repeat)
    if math.dist(pos, again) > 0.35 or abs(peak - other) > 5:
        raise Inconclusive("off-center section did not repeat")
    delta = np.rint(again - CENTER).astype(int)
    if not np.any(delta) or np.linalg.norm(delta) > 4:
        raise Inconclusive("section drift exceeds registered stage correction")
    return delta


class SectionTrackingInspection(ParkedRegisteredInspection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.section_events = []
        self.restore_xy = {}

    def patches(self, burst):
        values = []
        for frame in burst:
            path = self.folder / "frames" / (frame["frame_id"] + ".png")
            if digest(path) != frame["sha256"]:
                raise Inconclusive("section image digest mismatch")
            values.append(patch(path.read_bytes(), frame["bead_center_px"]))
        return values

    async def position(self, axis, target):
        move = super().position
        if axis != "focus":
            return await move(axis, target)
        if self.restore_xy:
            for k, v in self.restore_xy.items():
                await move(k, v)
            self.section_events[-1]["restored"] = self.last["frame_id"]
            self.restore_xy = {}
        first = await move(axis, target)
        features(first)
        if centered(first):
            return first
        if len(self.sampling["sections"]) >= 5:
            raise Inconclusive("winning section requires off-site positioning")
        origin = dict(self.dials)
        record = dict(original=[f["frame_id"] for f in first], origin=origin)
        self.section_events.append(record)
        repeat = await self.capture()
        record["repeat"] = [f["frame_id"] for f in repeat]
        if any(abs(v - self.dials[k]) > 0.05 for k, v in origin.items()):
            raise Inconclusive("stage drift during stationary reacquisition")
        delta = shift_for(first, repeat)
        before = self.patches(repeat)
        if min(float(np.vdot(a, b)) for a in before for b in self.donor_images) < 0.80:
            raise Inconclusive("off-center section lost its donor appearance")
        record["offset_px"] = delta.tolist()
        adjusted = repeat
        for i, k in enumerate(AXES):
            if delta[i]:
                self.restore_xy[k] = origin[k]
                adjusted = await move(k, origin[k] + float(delta[i]) / SCALE[i])
        record["adjusted"] = [f["frame_id"] for f in adjusted]
        actual = np.array([self.dials[k] - origin[k] for k in AXES]) * SCALE[:2]
        pos, peak = features(repeat)
        after, new_peak = features(adjusted)
        agreement = min(float(np.vdot(a, b)) for a in before for b in self.patches(adjusted))
        record.update(
            translation_residual_px=math.dist(pos - actual, after),
            minimum_patch_correlation=agreement,
            peak_change_dn=new_peak - peak,
        )
        if (
            not centered(adjusted)
            or record["translation_residual_px"] > 0.35
            or agreement < 0.98
            or abs(new_peak - peak) > 5
        ):
            raise Inconclusive("stage correction failed independent optical checks")
        return adjusted

    async def inspect(self, model, trace, decision):
        try:
            return await super().inspect(model, trace, decision)
        finally:
            write_json(self.folder / "section-tracking.json", self.section_events)
