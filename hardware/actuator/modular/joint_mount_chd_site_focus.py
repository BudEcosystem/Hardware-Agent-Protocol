"""Reacquire a marked lateral site using fixed-aperture photometry across focus."""

import argparse
import asyncio
from functools import partial
import math
from statistics import median

import numpy as np
from scipy.ndimage import gaussian_filter, map_coordinates

from bead_volume import SCALE
from joint_mount_chd_detector_sampling import selected_inspection
from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_layout import digest
from joint_mount_chd_measured_position import MeterInspection
from joint_mount_chd_tilt_bench import write_json
from rack_bead_focus import Inconclusive, Inspection


def xy_at(mark, dials):
    xy = np.asarray(mark["xy"], dtype=float) - SCALE[:2] * [
        dials[k] - mark["stage_deg"][i] for i, k in enumerate(("stage_x", "stage_y"))
    ]
    if xy.shape != (2,) or not np.all(np.isfinite(xy)) or np.any((xy < 5) | (xy > 42)):
        raise Inconclusive("marked site leaves the complete camera aperture")
    return xy.tolist()


def photometry(raw, xy):
    a = decoded(raw)
    signal = gaussian_filter(a - np.median(a), 1)
    y, x = np.unravel_index(signal.argmax(), a.shape)
    return dict(
        local_dn=float(map_coordinates(signal, [[xy[1]], [xy[0]]], order=1)[0]),
        brightest_xy=[int(x), int(y)],
        brightest_dn=float(signal[y, x]),
    )


class SiteInspection(MeterInspection):
    def __init__(self, *args, site, **kwargs):
        super().__init__(*args, **kwargs)
        self.site = site
        self.shutters = []
        self.stage = None
        original = self.prompt_builder

        def prompt(obs):
            if self.site:
                obs = dict(
                    obs,
                    task_site=dict(
                        reference_xy_px=self.site["xy"],
                        current_xy_px=xy_at(self.site, self.dials),
                        measurement="Measure focus at the registered lateral site, then verify the bead center from the camera.",
                    ),
                )
            return original(obs)

        self.prompt_builder = prompt

    async def capture(self):
        burst = await super().capture()
        xy = xy_at(self.site, self.dials) if self.site else [23.5, 23.5]
        rows = []
        for f in burst:
            path = self.folder / "frames" / (f["frame_id"] + ".png")
            if digest(path) != f["sha256"]:
                raise Inconclusive("site photometry lacks its camera receipt")
            rows.append(
                dict(frame_id=f["frame_id"], **photometry(path.read_bytes(), xy))
            )
        score = float(median(r["local_dn"] for r in rows))
        self.shutters.append(
            dict(
                stage=self.stage,
                dials=dict(self.dials),
                xy=xy,
                rows=rows,
                local_dn=score,
            )
        )
        if self.site:
            self.score = score
        return burst

    async def focus(self, positions, stage):
        self.stage = stage
        try:
            if self.site is None:
                return await super().focus(positions, stage)
            if stage == "refine":
                if self.anchor is None:
                    raise Inconclusive("missing image anchor for fine site focus")
                center = float(np.clip(self.dials["focus"], -36, 36))
                positions = [center + v for v in range(-24, 25, 8)]
            start = len(self.samples)
            await Inspection.focus(self, positions, stage)
            scores = [r["signal_dn"] for r in self.samples[start:]]
            if max(scores) - min(scores) < 8 or self.score < 8:
                raise Inconclusive("insufficient marked-site contrast across focus")
        finally:
            self.stage = None

    async def locate(self, model, trace):
        xy = await super().locate(model, trace)
        if self.site and math.dist(xy, xy_at(self.site, self.dials)) > 3:
            raise Inconclusive("image location disagrees with the marked site")
        return xy

    async def inspect(self, model, trace, decision):
        try:
            return await super().inspect(model, trace, decision)
        finally:
            write_json(
                self.folder / "site-shutters.json",
                dict(site=self.site, bursts=self.shutters),
            )


async def run(name):
    from joint_mount_chd_site_enrollment import verified

    spec = verified()
    field = spec["cases"][name]["field"]
    mark = spec["cases"][name]["mark"]
    folder, profile = await selected_inspection(
        field,
        name,
        lambda _: partial(SiteInspection, site=mark),
        reference_field="zeiss-fs000",
    )
    write_json(folder / "site-profile.json", profile)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name")
    asyncio.run(run(cli.parse_args().name))
