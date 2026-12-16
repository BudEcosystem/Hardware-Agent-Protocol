"""Replay optical section translations using the three images and actual stage receipts."""

import math
from statistics import median

import numpy as np

from bead_volume import CENTER, SCALE
from joint_mount_chd_lateral_audit import pixels
from joint_mount_chd_site_transfer import DONORS
from joint_mount_chd_strip_audit import read, digest

AXES = ("stage_x", "stage_y")


class SectionHold(Exception):
    pass


class SectionReplay:
    def __init__(self, folder, live, task):
        self.folder = folder
        self.events = iter(read(folder / "section-tracking.json"))
        self.shots = live["transmission"]["exposure_dials"]
        self.stream = [
            c for c in live["calls"] if c["name"] in ("turn_knob", "stream_frames")
        ]
        self.index = {
            c["result"][-1]["frame_id"]: i
            for i, c in enumerate(self.stream)
            if c["name"] == "stream_frames"
        }
        self.pending = {}
        self.donors = []
        for name, xy in zip(
            [n for n in task["files"] if n.endswith(".png")],
            task["shutter_xy"],
            strict=True,
        ):
            p = DONORS / task["donor"] / name
            assert digest(p) == task["files"][name]
            self.donors.append(pixels(p.read_bytes(), xy))

    def restore(self, take):
        if self.pending:
            event, targets = self.pending
            for axis, target in targets.items():
                ids = take(axis, target)
            assert event["restored"] == ids[-1]
            self.pending = {}

    def report(self, ids):
        i = self.index[ids[-1]]
        fs = self.stream[i]["result"]
        assert ids == [f["frame_id"] for f in fs]
        positions = np.asarray([f["bead_center_px"] for f in fs])
        peaks = [f["peak_dn"] for f in fs]
        mid = np.median(positions, axis=0)
        if (
            len(fs) != 3
            or min(peaks) < 8
            or max(peaks) >= 4090
            or not np.isfinite(positions).all()
        ):
            raise SectionHold("invalid optical section")
        if max(np.linalg.norm(positions - mid, axis=1)) > 0.35:
            raise SectionHold("unstable optical section")
        patches = []
        for frame in fs:
            p = self.folder / "frames" / (frame["frame_id"] + ".png")
            assert digest(p) == frame["sha256"]
            patches.append(pixels(p.read_bytes(), frame["bead_center_px"]))
        return (
            mid,
            median(peaks),
            max(np.linalg.norm(positions - CENTER, axis=1)),
            patches,
        )

    def verify(self, ids, take, *, winner=False):
        original, strength, off, _ = self.report(ids)
        if off <= 2.5:
            return ids
        if winner:
            raise SectionHold("winning section requires off-site positioning")
        event = next(self.events)
        origin = self.shots[ids[-1]]
        assert event["original"] == ids and event["origin"] == origin
        repeat = event["repeat"]
        assert self.index[repeat[-1]] == self.index[ids[-1]] + 1
        assert all(abs(origin[k] - self.shots[repeat[-1]][k]) <= 0.05 for k in origin)
        pos, signal, _, before = self.report(repeat)
        if math.dist(original, pos) > 0.35 or abs(signal - strength) > 5:
            raise SectionHold("off-center section did not repeat")
        offset = [round(float(v) - CENTER) for v in pos]
        if not any(offset) or math.hypot(*offset) > 4:
            raise SectionHold("section drift exceeds registered stage correction")
        assert event["offset_px"] == offset
        if min(np.corrcoef(a, b)[0, 1] for a in before for b in self.donors) < 0.80:
            raise SectionHold("off-center section lost its donor appearance")
        targets = {}
        for i, axis in enumerate(AXES):
            if offset[i]:
                targets[axis] = origin[axis]
                moved = take(axis, origin[axis] + offset[i] / SCALE[i])
        assert event["adjusted"] == moved
        dest = self.shots[moved[-1]]
        after, peak, off, patches = self.report(moved)
        expected = pos - np.asarray([dest[k] - origin[k] for k in AXES]) * SCALE[:2]
        residual = math.dist(expected, after)
        corr = min(np.corrcoef(a, b)[0, 1] for a in before for b in patches)
        assert abs(corr - event["minimum_patch_correlation"]) < 1e-10
        assert abs(residual - event["translation_residual_px"]) < 1e-10
        assert peak - signal == event["peak_change_dn"]
        if off > 2.5 or residual > 0.35 or corr < 0.98 or abs(peak - signal) > 5:
            raise SectionHold("stage correction failed independent optical checks")
        self.pending = (event, targets)
        return moved

    def exhausted(self):
        assert next(self.events, None) is None
