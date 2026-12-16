"""Run the four-knob microscope with a specified restoring couple in each power loop."""

import argparse
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
from joint_mount_chd_harness_microscope import (
    CASE,
    DressedMount,
    INSTALLATION,
    LAYOUT,
    SOURCES,
    SteppedInspection,
    WiredLayout,
    acceptance,
    model_digest,
    routes,
)


@dataclass
class ElasticMount(DressedMount):
    branch_k_nm_rad: float = 1.0
    root_neutral_deg: float = 0.0
    elastic_scenes: dict = field(default_factory=dict)
    first_overload: dict = field(default_factory=dict)

    def __post_init__(self):
        super().__post_init__()
        if not np.isfinite(self.root_neutral_deg) or abs(self.root_neutral_deg) > 65:
            raise ValueError("Root neutral must lie within joint travel")
        if not np.isfinite(self.branch_k_nm_rad) or self.branch_k_nm_rad < 0:
            raise ValueError("Specify a finite nonnegative loop stiffness")

    def mass_scene(self, xml, layout):
        root = ET.fromstring(super().mass_scene(xml, layout))
        branches = routes(layout.to_spec())
        for b in branches:
            count = sum(other.module_index > b.module_index for other in branches)
            hinge = root.find(f".//joint[@name='axis{b.module_index}']")
            hinge.set("stiffness", str(count * self.branch_k_nm_rad))
            hinge.set(
                "springref",
                str(self.root_neutral_deg)
                if b.module_index == 0 and self.root_neutral_deg
                else "0",
            )
        changed = ET.tostring(root, encoding="unicode")
        role = "workcell" if 'name="tool-mouth"' in xml else "registration"
        self.elastic_scenes[role] = sha256(changed.encode()).hexdigest()
        return changed

    def demands(self, plant, static, reaction):
        # MuJoCo's gravity bias excludes the passive spring force. The drive
        # must oppose that force at the held pose, in addition to the tool load.
        spring = static.qfrc_spring
        loads = super().demands(plant, static, reaction + spring)
        if self.refusal and not self.first_overload:
            j = self.refusal["joint"] - 1
            tcp = static.site("tcp")
            point = (
                tcp.xpos
                + self.refusal["contact_mm"] * 0.001 * tcp.xmat.reshape(3, 3)[:, 2]
            )
            lever = np.linalg.norm(np.cross(static.xaxis[j], point - static.xanchor[j]))
            self.first_overload = dict(
                bias_nm=static.qfrc_bias.tolist(),
                spring_nm=spring.tolist(),
                force_lever_m=float(lever),
                without_spring_nm=float(
                    abs((static.qfrc_bias - reaction)[j]) + 10 * lever
                ),
            )
        return loads


async def acquire(folder, stiffness, neutral):
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("Unexpected model checkpoint")
    folder.mkdir(parents=True, exist_ok=False)
    mount = ElasticMount(2, 170, branch_k_nm_rad=stiffness, root_neutral_deg=neutral)
    meta = dict(
        case=CASE,
        started_at=datetime.now(timezone.utc).isoformat(),
        state="started",
        model_sha256=acceptance.CHECKPOINT,
        dressed_identity=WiredLayout.read(LAYOUT).identity,
        source_sha256={
            p.name: acceptance.digest(p) for p in [*SOURCES, Path(__file__)]
        },
    )
    acceptance.save(folder / "installation.json", meta)
    token = INSTALLATION.set(mount)
    try:
        meta["capture"] = await acceptance.run_case(
            CASE, folder, inspection_type=SteppedInspection
        )
        meta["state"] = "acquired"
    except BaseException as exc:
        meta.update(state="interrupted", error_type=type(exc).__name__)
        raise
    finally:
        INSTALLATION.reset(token)
        meta.update(
            ended_at=datetime.now(timezone.utc).isoformat(), mount=asdict(mount)
        )
        acceptance.save(folder / "installation.json", meta)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("stiffness", type=float)
    p.add_argument("--root-neutral-deg", type=float, default=0.0)
    args = p.parse_args()
    asyncio.run(acquire(args.output.resolve(), args.stiffness, args.root_neutral_deg))
