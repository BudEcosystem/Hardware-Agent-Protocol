"""Acquire a stepped four-knob work order with the four power branches on the arm."""

import argparse
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from joint_mount_chd_workcell_mount_trial import (
    CASE,
    INSTALLATION,
    InclinedMount,
    acceptance,
)
from joint_mount_chd_force_live import model_digest
from joint_mount_chd_harness_loads import CASES, DEST, LAYOUT, dressed_xml, routes
from joint_mount_chd_harness_trial import WiredLayout
from joint_mount_chd_stepped_inspection import SteppedInspection
from hashlib import sha256
import numpy as np

HERE = Path(__file__).resolve().parent
OUT = DEST / "microscope"
SOURCES = [
    Path(__file__),
    Path(acceptance.__file__),
    *[
        HERE / n
        for n in (
            "joint_mount_chd_harness_trial.py",
            "joint_mount_chd_harness_loads.py",
            "joint_mount_chd_layout.py",
            "joint_mount_guide_trial.py",
            "joint_mount_chd_foundation_registration.py",
            "joint_mount_chd_bearing_gravity.py",
            "joint_mount_chd_workcell_mount.py",
            "joint_mount_chd_stepped_inspection.py",
            "joint_mount_chd_camera_steps.py",
        )
    ],
]


@dataclass
class DressedMount(InclinedMount):
    cable_density_kg_m = CASES["extra"][0]
    scene_hashes: dict = field(default_factory=dict)
    observed_cable_mass_kg: float = 0

    def mass_scene(self, xml, layout):
        if layout.to_spec() != WiredLayout.read(LAYOUT).to_spec():
            raise ValueError("Power branches require the fitted four-axis pickup")
        changed = dressed_xml(
            xml,
            layout,
            routes(layout.to_spec()),
            self.cable_density_kg_m,
            *CASES["extra"][1:],
        )
        role = "workcell" if 'name="tool-mouth"' in xml else "registration"
        tag = sha256(changed.encode()).hexdigest()
        if self.scene_hashes.setdefault(role, tag) != tag:
            raise ValueError("Inconsistent dressed scene during this work order")
        return changed

    def configure(self, plant):
        super().configure(plant)
        model = plant.model
        self.observed_cable_mass_kg = sum(
            float(m)
            for i, m in enumerate(model.body_mass)
            if model.body(i).name.startswith("dc-")
        )
        budget = sum(
            (b.one_way_m - 0.5) * self.cable_density_kg_m
            for b in routes(plant.layout.to_spec())
        )
        np.testing.assert_allclose(self.observed_cable_mass_kg, budget, atol=1e-12)


async def acquire(folder):
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("Microscope model checkpoint differs")
    folder.mkdir(parents=True, exist_ok=False)
    mount = DressedMount(2, 170)
    data = dict(
        started_at=datetime.now(timezone.utc).isoformat(),
        case=CASE,
        state="started",
        model_sha256=acceptance.CHECKPOINT,
        dressed_identity=WiredLayout.read(LAYOUT).identity,
        source_sha256={p.name: acceptance.digest(p) for p in SOURCES},
    )
    acceptance.save(folder / "installation.json", data)
    token = INSTALLATION.set(mount)
    try:
        data["capture"] = await acceptance.run_case(
            CASE, folder, inspection_type=SteppedInspection
        )
        data["state"] = "acquired"
    except BaseException as exc:
        data.update(state="interrupted", error_type=type(exc).__name__)
        raise
    finally:
        INSTALLATION.reset(token)
        data.update(
            ended_at=datetime.now(timezone.utc).isoformat(), mount=asdict(mount)
        )
        acceptance.save(folder / "installation.json", data)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    asyncio.run(acquire(p.parse_args().output.resolve()))
