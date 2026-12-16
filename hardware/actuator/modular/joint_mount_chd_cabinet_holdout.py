"""Exercise the dim bead field after matching the elastic model's boundary datums."""

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
import numpy as np

from joint_mount_chd_cabinet_guide import DEST, landmarks
from joint_mount_chd_cabinet_guided_inspection import (
    GuidedMount,
    SOURCES as GUIDED,
    compiled,
    shape_check,
    survey,
)
from joint_mount_chd_cabinet_clearance import PANEL_LOW, PANEL_HIGH
from joint_mount_chd_root_cable import LEADS
from joint_mount_chd_clamped_microscope import (
    INSTALLATION,
    SteppedInspection,
    acceptance,
    model_digest,
)

CASE = "indexed-offset-dim"
SOURCES = [*GUIDED, Path(__file__)]


def match_datums(model):
    errors = {}
    for name, target in [
        *landmarks(),
        ("cabinet-panel-low", PANEL_LOW),
        ("cabinet-panel-high", PANEL_HIGH),
        ("bend-support-low", [-150, -58, 0]),
        ("bend-support-high", [-59, 31, 57]),
    ]:
        site = model.site(name)
        if site.bodyid[0] != 0:
            raise ValueError("cabinet datum is mobile")
        error = float(np.linalg.norm(site.pos * 1000 - target))
        if error > 1e-6:
            raise ValueError(
                f"{name} differs from the registered rod boundary by {error:.3f} mm"
            )
        errors[name] = error
    return max(errors.values())


@dataclass
class RegisteredMount(GuidedMount):
    datum_error_mm: float = 0.0

    def configure(self, plant):
        self.datum_error_mm = match_datums(plant.model)
        super().configure(plant)


async def run():
    folder = DEST / "dim-field"
    folder.mkdir(exist_ok=False)
    mount = RegisteredMount(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=35.0,
    )
    rec = dict(
        state="started",
        case=CASE,
        started_at=datetime.now(timezone.utc).isoformat(),
        model_sha256=acceptance.CHECKPOINT,
        leads=[asdict(v) for v in LEADS],
        sources={p.name: acceptance.digest(p) for p in SOURCES},
    )
    token = INSTALLATION.set(mount)
    try:
        model = compiled(mount)
        rec["matched_datum_error_mm"] = match_datums(model)
        rec.update(preflight=survey(model), elastic_preflight=shape_check(model))
        if not (rec["preflight"]["accepted"] and rec["elastic_preflight"]["accepted"]):
            raise ValueError("fixture clearance")
        if model_digest() != acceptance.CHECKPOINT:
            raise ValueError("microscope checkpoint unavailable")
        acceptance.save(folder / "installation.json", rec)
        rec["capture"] = await acceptance.run_case(
            CASE, folder, inspection_type=SteppedInspection
        )
        rec["state"] = "acquired"
    finally:
        INSTALLATION.reset(token)
        rec.update(mount=asdict(mount), ended_at=datetime.now(timezone.utc).isoformat())
        acceptance.save(folder / "installation.json", rec)


if __name__ == "__main__":
    asyncio.run(run())
