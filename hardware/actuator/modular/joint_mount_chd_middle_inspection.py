"""Exercise both J2-to-J3 power leads through the ordinary HMS microscope workflow."""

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
from joint_mount_chd_routed_inspection import RoutedMount
from joint_mount_chd_middle_cable import (
    BASE,
    DEST,
    JACKET_MM,
    LEADS,
    geometry,
    sections,
)
from joint_mount_chd_swept_cable import (
    BLOCK,
    chain,
    fixture_boxes,
    fixture_bound,
    local_boxes,
)
from kit import Layout


def balls(uq, lead, slices):
    g = geometry(uq, lead)
    p = sections(lead, g, (np.arange(slices) + 0.5) / slices).reshape(len(uq), -1, 3)
    return p, JACKET_MM / 2 + g["lengths"] / (2 * slices)


@dataclass
class MiddleMount(RoutedMount):
    clocks: tuple = (0, 270, 0, 180)
    stand_x_mm: float = -31.0
    stand_y_mm: float = 290.0
    middle_checks: list = field(default_factory=list)

    def configure(self, plant):
        super().configure(plant)
        state = mujoco.MjData(plant.model)
        mujoco.mj_forward(plant.model, state)
        fixtures = fixture_boxes(plant.model, state)
        assert len(fixtures) == 25
        kit = Layout.read(BASE / "layout.json")
        native_screen, native_segment = plant.screen, plant.drive_segment
        samples = None

        def screen(d, static):
            native_screen(d, static)
            if samples is not None:
                samples.append(plant.observed.qpos.copy())

        def segment(kind, start, end, *args, **kwargs):
            nonlocal samples
            samples = []
            try:
                result = native_segment(kind, start, end, *args, **kwargs)
                q = np.array(samples)
            finally:
                samples = None
            if len(q) == 0:
                raise ValueError("missing J2-to-J3 preview")
            ids = np.pad(np.arange(len(q)), (0, (-len(q)) % BLOCK), mode="edge")
            f = chain(kit, q[ids])["4-fixed"]
            u, ix = np.unique(q[ids, 1], return_inverse=True)
            checks = []
            for lead in LEADS:
                pts, r = balls(u, lead, 16)
                lo, hi, rad = local_boxes(
                    pts[ix], r[ix], f, np.broadcast_to(np.eye(4), f.shape), BLOCK
                )
                cases = [("table", lo[:, :, 2] - rad)]
                cases.extend(
                    (o["name"], fixture_bound(lo, hi, rad, o)) for o in fixtures
                )
                name, gap = min(cases, key=lambda e: e[1].min())
                i, j = np.unravel_index(gap.argmin(), gap.shape)
                window = ids.reshape(-1, BLOCK)[i]
                checks.append(
                    dict(
                        lane=lead.lane,
                        obstacle=name,
                        minimum_mm=float(gap[i, j]),
                        slice=int(j),
                        window_load_deg=np.rad2deg(q[window]).tolist()
                        if gap[i, j] <= 0
                        else [],
                    )
                )
            self.middle_checks.append(dict(segment=kind, samples=len(q), leads=checks))
            worst = min(checks, key=lambda c: c["minimum_mm"])
            if worst["minimum_mm"] <= 0:
                raise ValueError(
                    f"J2-to-J3 channel {worst['lane']} clearance to {worst['obstacle']} unproved ({worst['minimum_mm']:.2f} mm bound)"
                )
            return result

        plant.screen = screen
        plant.drive_segment = segment


async def run(height, folder):
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("microscope checkpoint unavailable")
    folder.mkdir(exist_ok=False, parents=True)
    mount = MiddleMount(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=height,
    )
    here = Path(__file__).parent
    rec = dict(
        started_at=datetime.now(timezone.utc).isoformat(),
        case=CASE,
        state="started",
        leads=[asdict(l) for l in LEADS],
        model_sha256=acceptance.CHECKPOINT,
        sources={
            p.name: acceptance.digest(p)
            for p in [
                *PROVENANCE,
                GEOMETRY,
                here / "joint_mount_chd_routed_inspection.py",
                here / "joint_mount_chd_swept_cable.py",
                here / "joint_mount_chd_distal_cable.py",
                here / "joint_mount_chd_middle_cable.py",
                Path(__file__),
            ]
        },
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
    cli.add_argument("case")
    args = cli.parse_args()
    asyncio.run(run(args.height, DEST / args.case))
