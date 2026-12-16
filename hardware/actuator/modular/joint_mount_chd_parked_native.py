"""Compare native shutter pixels with calibrated parked exposures before a knob move."""

from itertools import product

import numpy as np
from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_section_tracking import SectionTrackingInspection
from joint_mount_chd_strip_audit import ROOT, digest
from rack_bead_focus import Inconclusive


def crop(a, x=0, y=0):
    return a[4 + y : 44 + y, 4 + x : 44 + x]


def rms(a):
    return float(np.sqrt(np.mean(np.square(a))))


def library(gallery):
    out = {}
    for label, entry in gallery.items():
        shots = []
        for fid, expected in entry["files"].items():
            p = ROOT / entry["run"] / "frames" / (fid + ".png")
            if digest(p) != expected:
                raise ValueError("parked reference shutter changed")
            shots.append(decoded(p.read_bytes()).astype(float))
        if len(shots) != 3:
            raise ValueError("three calibration shutters required")
        noise = float(
            np.median(
                [rms(crop(shots[i] - shots[j])) for i, j in ((0, 1), (0, 2), (1, 2))]
            )
        )
        if not 0.25 <= noise <= 2:
            raise ValueError("parked calibration noise outside the enrolled range")
        out[label] = (np.median(shots, axis=0), noise)
    return out


def compare(frame, reference):
    actual = crop(frame)
    options = []
    for dx, dy in product((-1, 0, 1), repeat=2):
        x = crop(reference, dx, dy)
        centered = x - x.mean()
        power = np.sum(centered**2)
        if power <= 0:
            raise ValueError("flat parked reference")
        scale = float(
            np.clip(np.sum(centered * (actual - actual.mean())) / power, 0.90, 1.10)
        )
        offset = float(np.clip(np.mean(actual - scale * x), -2, 2))
        diff = actual - (scale * x + offset)
        peak = max(
            rms(diff[y : y + 20, i : i + 20]) for i, y in product((0, 20), repeat=2)
        )
        options.append((rms(diff), peak, dx, dy, scale, offset))
    err, peak, dx, dy, scale, offset = min(options)
    return dict(
        rms_dn=err, worst_quadrant_dn=peak, shift=[dx, dy], gain=scale, offset_dn=offset
    )


def match(frame, references, required):
    if frame.shape != (48, 48) or not np.isfinite(frame).all():
        raise ValueError("invalid parked image")
    scores = {label: compare(frame, ref) for label, (ref, _) in references.items()}
    first, second = sorted(scores, key=lambda k: scores[k]["rms_dn"])[:2]
    noise = references[first][1]
    winner = scores[first]
    # Scale the tests to the differences between independent calibration shutters.
    gap = scores[second]["rms_dn"] - winner["rms_dn"]
    accepted = (
        first == required
        and winner["rms_dn"] < 2 * noise
        and winner["worst_quadrant_dn"] < 3 * noise
        and gap > 4 * noise
    )
    return dict(
        best=first,
        second=second,
        noise_dn=noise,
        gap_dn=gap,
        matches=bool(accepted),
        fits=scores,
    )


class NativeParkedInspection(SectionTrackingInspection):
    def __init__(self, *args, native_library, **kwargs):
        super().__init__(*args, **kwargs)
        self.native_library = native_library

    def gate(self):
        base = super().gate()
        coarse = base["released"]
        native = []
        for fid in base["frames"]:
            # super().gate has just authenticated the same three shutter bytes.
            p = self.folder / "frames" / (fid + ".png")
            native.append(
                match(decoded(p.read_bytes()), self.native_library, self.required)
            )
        checks = [
            row["matches"]
            and prior["best"] == self.required
            and prior["scores"][self.required] >= 0.92
            for row, prior in zip(native, base["shutters"], strict=True)
        ]
        base.update(
            coarse_released=coarse, native_shutters=native, released=all(checks)
        )
        return base
