"""Inspect the enrolled bead field with all six exposed power spans installed."""

import argparse
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import mujoco
import numpy as np

from joint_mount_chd_clamped_microscope import (
    CASE,
    GEOMETRY,
    INSTALLATION,
    PROVENANCE,
    SteppedInspection,
    acceptance,
    model_digest,
)
from joint_mount_chd_middle_clearance import section_slice
from joint_mount_chd_middle_inspection import MiddleMount
from joint_mount_chd_root_fixture import refine_fixture
from joint_mount_chd_root_cable import DEST, JACKET_MM, LEADS, geometry
from joint_mount_chd_middle_cable import sections
from joint_mount_chd_swept_cable import fixture_boxes, fixture_bound

HERE = Path(__file__).parent
SOURCES = [
    *PROVENANCE,
    GEOMETRY,
    *(
        HERE / ("joint_mount_chd_" + name + ".py")
        for name in (
            "root_fixture",
            "root_cable",
            "root_inspection",
            "middle_clearance",
            "middle_inspection",
            "middle_cable",
            "routed_inspection",
            "swept_cable",
            "distal_cable",
        )
    ),
]


def root_clearances(q, fixtures, slices):
    angles, ticks = np.unique(q[:, 0], return_index=True)
    rows = []
    for lead in LEADS:
        g = geometry(angles, lead)
        best = {}
        for start in range(0, len(angles), 256):
            z = section_slice(g, slice(start, start + 256))
            p = sections(lead, z, (np.arange(slices) + 0.5) / slices).reshape(
                -1, 4 * slices, 3
            )
            rad = JACKET_MM / 2 + np.repeat(z["lengths"] / (2 * slices), slices, axis=1)

            def register(name, gaps):
                i, j = np.unravel_index(gaps.argmin(), gaps.shape)
                if name not in best or gaps[i, j] < best[name]["mm"]:
                    idx = ticks[start + i]
                    best[name] = dict(
                        mm=float(gaps[i, j]),
                        tick=int(idx),
                        pose_deg=np.rad2deg(q[idx]).tolist(),
                        arc=int(j // slices),
                    )

            register("table", p[:, :, 2] - rad)
            for o in fixtures:
                broad = fixture_bound(p, p, rad, o)
                if broad.min() > 0:
                    register(o["name"], broad)
                    continue
                gap, i, arc = refine_fixture(lead, z, o)
                if o["name"] not in best or gap < best[o["name"]]["mm"]:
                    idx = ticks[start + i]
                    best[o["name"]] = dict(
                        mm=gap,
                        tick=int(idx),
                        pose_deg=np.rad2deg(q[idx]).tolist(),
                        arc=arc,
                        midpoint_bound_mm=float(broad.min()),
                        method="finite chord and circular sag",
                    )
        name = min(best, key=lambda k: best[k]["mm"])
        rows.append(dict(lane=lead.lane, obstacle=name, **best[name]))
    return rows


@dataclass
class RootMount(MiddleMount):
    clocks: tuple = (90, 270, 0, 180)
    stand_x_mm: float = -105.0
    stand_y_mm: float = 38.0
    root_checks: list = field(default_factory=list)

    def configure(self, plant):
        super().configure(plant)
        state = mujoco.MjData(plant.model)
        mujoco.mj_forward(plant.model, state)
        fixtures = fixture_boxes(plant.model, state)
        previous_screen, previous_segment = plant.screen, plant.drive_segment
        samples = None

        def screen(data, static):
            previous_screen(data, static)
            if samples is not None:
                samples.append(plant.observed.qpos.copy())

        def segment(kind, start, end, *args, **kwargs):
            nonlocal samples
            samples = []
            try:
                result = previous_segment(kind, start, end, *args, **kwargs)
                q = np.stack(samples)
            finally:
                samples = None
            rows = root_clearances(q, fixtures, 32)
            self.root_checks.append(dict(segment=kind, samples=len(q), leads=rows))
            worst = min(rows, key=lambda r: r["mm"])
            if worst["mm"] <= 0:
                raise ValueError(
                    f"J1-to-J2 channel {worst['lane']} clearance to {worst['obstacle']} unproved ({worst['mm']:.2f} mm bound)"
                )
            return result

        plant.screen, plant.drive_segment = screen, segment


async def run(height, name):
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("microscope checkpoint unavailable")
    folder = DEST / name
    folder.mkdir(exist_ok=False, parents=True)
    mount = RootMount(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=height,
    )
    rec = dict(
        started_at=datetime.now(timezone.utc).isoformat(),
        case=CASE,
        state="started",
        leads=[asdict(lead) for lead in LEADS],
        model_sha256=acceptance.CHECKPOINT,
        sources={p.name: acceptance.digest(p) for p in SOURCES},
    )
    acceptance.save(folder / "installation.json", rec)
    token = INSTALLATION.set(mount)
    try:
        rec["capture"] = await acceptance.run_case(
            CASE, folder, inspection_type=SteppedInspection
        )
        rec["state"] = "acquired"
    finally:
        INSTALLATION.reset(token)
        rec.update(ended_at=datetime.now(timezone.utc).isoformat(), mount=asdict(mount))
        acceptance.save(folder / "installation.json", rec)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("height", type=float)
    cli.add_argument("name")
    args = cli.parse_args()
    asyncio.run(run(args.height, args.name))
