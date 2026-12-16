"""Verify an independently enrolled parked field before offering the first microscope motion."""

import json
import numpy as np

from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_layout import digest
from joint_mount_chd_registered_grid import RegisteredGridInspection
from joint_mount_chd_tilt_bench import write_json
from rack_bead_focus import Inconclusive


def vector(a, dx=0, dy=0):
    # Fixed 40×40 detector overlap across the nine integer registrations.
    tile = a[4 + dy : 44 + dy, 4 + dx : 44 + dx].reshape(10, 4, 10, 4).mean(axis=(1, 3))
    if np.max(tile) - np.median(tile) < 8:
        return None
    v = tile.ravel() - np.mean(tile)
    return v / np.linalg.norm(v)


def identify(frames, gallery, required):
    if len(frames) != 3 or len(gallery) < 2 or required not in gallery:
        raise ValueError("incomplete parked image enrollment")
    rows = []
    for raw in frames:
        current = vector(decoded(raw))
        scores = {}
        for label, templates in gallery.items():
            scores[label] = max(
                (
                    float(current @ v)
                    for v in templates
                    if v is not None and current is not None
                ),
                default=-1.0,
            )
        ranked = sorted(scores, key=scores.get, reverse=True)
        best, second = ranked[:2]
        rows.append(
            dict(
                scores=scores,
                best=best,
                gap=scores[best] - scores[second],
                matches=best == required
                and scores[best] >= 0.92
                and scores[best] - scores[second] >= 0.10,
            )
        )
    return dict(
        required=required, shutters=rows, released=all(r["matches"] for r in rows)
    )


class ParkedRegisteredInspection(RegisteredGridInspection):
    def __init__(self, *args, gallery, required, **kwargs):
        super().__init__(*args, **kwargs)
        self.gallery = gallery
        self.required = required
        self.parked = None

    def gate(self):
        if any(abs(v) > 0.05 for v in self.dials.values()):
            raise Inconclusive("parked registration needs the home dials")
        burst = next(
            c["result"] for c in reversed(self.op.calls) if c["name"] == "stream_frames"
        )
        raw = []
        for f in burst:
            p = self.folder / "frames" / (f["frame_id"] + ".png")
            if digest(p) != f["sha256"]:
                raise Inconclusive("parked shutter digest mismatch")
            raw.append(p.read_bytes())
        self.parked = dict(
            **identify(raw, self.gallery, self.required),
            frames=[f["frame_id"] for f in burst],
            dials=dict(self.dials),
        )
        return self.parked

    async def inspect(self, model, trace, decision):
        async def authorize(model, prompt, choices, trace):
            if self.parked is None:
                gate = self.gate()
                cut = prompt.index("{")
                obs = json.loads(prompt[cut:])
                obs["parked_field"] = gate
                if gate["released"]:
                    prompt = prompt[:cut] + json.dumps(obs)
                else:
                    choices = ["hold"]
                    obs["pending"] = choices
                    prompt = (
                        "The parked shutters did not verify the requested field. Select hold. "
                        + json.dumps(obs)
                    )
                action = await decision(model, prompt, choices, trace)
                if not gate["released"] and action != "hold":
                    raise Inconclusive("parked field not authorized")
                return action
            return await decision(model, prompt, choices, trace)

        try:
            return await super().inspect(model, trace, authorize)
        finally:
            write_json(self.folder / "parked-gate.json", self.parked)
