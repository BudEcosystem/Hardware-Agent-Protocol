"""Return a recorded XY site using a measured stage and paired donor images."""

import math
from itertools import combinations

import numpy as np
from scipy.ndimage import map_coordinates

from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_fine_return import FineReturnInspection
from joint_mount_chd_layout import digest
from joint_mount_chd_native_spot import refine
from joint_mount_chd_site_focus import xy_at
from joint_mount_chd_tilt_bench import write_json
from joint_mount_chd_visual import ImageInspection
from rack_bead_focus import Inconclusive


def patch(raw, xy):
    data = decoded(raw)
    if min(*xy, 47 - xy[0], 47 - xy[1]) < 6:
        raise Inconclusive("registered patch crosses detector edge")
    yy, xx = np.mgrid[-6:7, -6:7]
    vals = map_coordinates(data, [yy + xy[1], xx + xy[0]], order=1)
    vals -= np.mean(vals)
    norm = np.linalg.norm(vals)
    if norm < 1:
        raise Inconclusive("unresolved donor patch")
    return vals / norm


def compare(raws, donors, expected):
    rows = []
    for raw in raws:
        fit, detail = refine(raw, dict(status="located", x=expected[0], y=expected[1]))
        row = dict(native=fit, detail=detail)
        rows.append(row)
        if fit["status"] != "located":
            return rows, "native spot disagrees with registered feature"
        xy = [fit["x"], fit["y"]]
        row["mark_distance_px"] = math.dist(xy, expected)
        current = patch(raw, xy)
        row["donor_correlation"] = [float(np.sum(current * d)) for d in donors]
        if row["mark_distance_px"] > 2.5 or min(row["donor_correlation"]) < 0.80:
            return rows, "live spot differs from donor registration or image"
    centers = [[r["native"][k] for k in ("x", "y")] for r in rows]
    if (
        len(centers) != 3
        or max(math.dist(a, b) for a, b in combinations(centers, 2)) > 0.75
    ):
        return rows, "registered spot moved during stationary shutters"
    return rows, None


class RegisteredXYInspection(FineReturnInspection):
    def __init__(self, *args, donor_images, **kwargs):
        super().__init__(*args, **kwargs)
        self.donor_images = donor_images
        self.matches = []
        self.corrections = []
        self.observation = None
        parent = self.prompt_builder

        def prompt(obs):
            if self.observation and obs["frame_id"] == self.observation["frame_id"]:
                obs = dict(obs, registered_stage=self.observation)
            return parent(obs)

        self.prompt_builder = prompt

    async def locate(self, model, trace):
        try:
            await ImageInspection.locate(self, model, trace)
        except Inconclusive:
            self.require_healthy()
            if (
                not trace
                or trace[-1].get("frame_id") != self.last["frame_id"]
                or trace[-1].get("native_spot_fit", {}).get("reason")
                != "model and native positions differ"
            ):
                raise
        await self.verify_pose("registered lateral observation")
        burst = next(
            c["result"] for c in reversed(self.op.calls) if c["name"] == "stream_frames"
        )
        assert burst[-1] == self.last and len(burst) == 3
        raws = []
        for f in burst:
            p = self.folder / "frames" / (f["frame_id"] + ".png")
            if digest(p) != f["sha256"]:
                raise Inconclusive("registered burst digest mismatch")
            raws.append(p.read_bytes())
        xy = xy_at(self.site, self.dials)
        rows, why = compare(raws, self.donor_images, xy)
        rec = dict(
            frame_id=self.last["frame_id"],
            frames=[f["frame_id"] for f in burst],
            mark_xy=xy,
            rows=rows,
            reason=why,
        )
        self.matches.append(rec)
        if why:
            raise Inconclusive(why)
        centers = [[row["native"][k] for k in ("x", "y")] for row in rows]
        all_centered = all(
            math.dist(pos, [23.5, 23.5]) <= 1.5
            for pos in centers + [f["bead_center_px"] for f in burst]
        )
        self.observation = dict(
            frame_id=self.last["frame_id"],
            registered_xy_px=xy,
            observed_centroids_px=centers,
            minimum_patch_correlation=min(min(r["donor_correlation"]) for r in rows),
            all_shutters_centered=all_centered,
            task="Center is the projected donor site. Each shutter independently checks its appearance and position.",
        )
        self.anchor = (
            dict(
                frame_id=self.last["frame_id"], xy=centers[-1], dials=dict(self.dials)
            ),
            raws[-1],
        )
        return xy

    async def turn(self, k, v):
        if k not in ("stage_x", "stage_y"):
            return await super().turn(k, v)
        if abs(v) > self.limit:
            raise Inconclusive("registered lateral request exceeds measured travel")
        before = dict(self.dials)
        rec = dict(axis=k, target_deg=v, initial_frame=self.last["frame_id"])
        self.corrections.append(rec)
        burst = await super().turn(k, v)
        rec["first_frame"] = self.last["frame_id"]
        for axis in before:
            if axis != k and abs(self.dials[axis] - before[axis]) > 0.1:
                raise Inconclusive("another dial moved during registered positioning")
        error = v - self.dials[k]
        if abs(error) <= 0.1:
            return burst
        cmd = round(v, 3) + error
        if error * (self.dials[k] - before[k]) <= 0 or abs(cmd) > self.limit:
            raise Inconclusive(
                "registered correction lacks a measured same-direction approach"
            )
        await self.verify_pose("registered lateral return")
        burst = await super().turn(k, cmd)
        rec["correction_command_deg"] = round(cmd, 3)
        rec["final_frame"] = self.last["frame_id"]
        if abs(self.dials[k] - v) > 0.1 or any(
            abs(self.dials[a] - before[a]) > 0.1 for a in before if a != k
        ):
            raise Inconclusive(
                "registered lateral readback missed the requested position"
            )
        return burst

    async def inspect(self, model, trace, decision):
        async def choose(model, prompt, choices, trace):
            if any(c in choices for c in ("finish", "report_exposure_limit")) and not (
                self.observation
                and self.observation["frame_id"] == self.last["frame_id"]
                and self.observation["all_shutters_centered"]
            ):
                raise Inconclusive(
                    "final shutters do not center the registered feature"
                )
            return await decision(model, prompt, choices, trace)

        try:
            return await super().inspect(model, trace, choose)
        finally:
            write_json(
                self.folder / "lateral-readback.json",
                dict(matches=self.matches, corrections=self.corrections),
            )
