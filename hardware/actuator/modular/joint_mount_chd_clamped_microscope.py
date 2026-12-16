"""Run the stepped microscope with four weighed-by-CAD stator clamp assemblies."""

import argparse
import asyncio
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import xml.etree.ElementTree as ET

import mujoco
import numpy as np
from joint_mount_chd_loop_microscope import (
    CASE,
    INSTALLATION,
    LAYOUT,
    SOURCES,
    ElasticMount,
    SteppedInspection,
    WiredLayout,
    acceptance,
    model_digest,
)
from joint_mount_chd_harness_loads import DEST
from twin import vec

OUT = DEST / "post-clamp"
GEOMETRY = OUT / "geometry.json"
PROVENANCE = [
    *SOURCES,
    Path(__file__).with_name("joint_mount_chd_loop_microscope.py"),
    Path(__file__).with_name("joint_mount_socket_trial.py"),
    Path(__file__).with_name("joint_mount_guide_contact.py"),
    Path(__file__),
]


def material_properties(props):
    masses = np.array([v["mass_kg"] for v in props.values()])
    centers = np.array([v["center_m"] for v in props.values()])
    center = np.average(centers, axis=0, weights=masses)
    tensor = sum(np.asarray(v["inertia_kgm2"]) for v in props.values())
    for m, r in zip(masses, centers - center):
        tensor += m * (np.dot(r, r) * np.eye(3) - np.outer(r, r))
    return masses.sum(), center, tensor


def pairs_for(model):
    clamps = [
        i for i in range(model.ngeom) if model.geom(i).name.startswith("clamp-box-")
    ]
    if len(clamps) != 4:
        raise ValueError("expected four installed jacket clamps")
    pairs = []
    for i in clamps:
        parent = model.body_parentid[model.geom_bodyid[i]]
        for j, b in enumerate(model.geom_bodyid):
            # The clamp grips its stationary cage posts. The rotor and every
            # other moving body, the tool, station fixtures, table and peers count.
            if i == j or b == parent or (j in clamps and j < i):
                continue
            pairs.append((i, j))
    return np.asarray(pairs)


@dataclass
class ClampedMount(ElasticMount):
    clamp_geometry = GEOMETRY
    clocks: tuple = (0, 0, 0, 0)
    built_scenes: dict = field(default_factory=dict)
    clamp_station_mass_kg: float = 0.0
    clamp_pairs: int = 0
    paired_light: bool = False

    def mass_scene(self, xml, layout):
        if len(self.clocks) != 4 or any(
            a not in (0, 90, 180, 270) for a in self.clocks
        ):
            raise ValueError("specify four quarter-turn mount clocks")
        root = ET.fromstring(super().mass_scene(xml, layout))
        prop = json.loads(self.clamp_geometry.read_bytes())["parts"]
        m, center, J = material_properties(prop)
        joints = [i for i, (part, _) in enumerate(layout.modules) if part == "joint"]
        for axis, (i, clock) in enumerate(zip(joints, self.clocks, strict=True), 1):
            parent = root.find(f".//body[@name='joint{i}']")
            body = ET.SubElement(
                parent, "body", name=f"power-clamp-{axis}", euler=f"0 0 {clock}"
            )
            ET.SubElement(
                body,
                "inertial",
                mass=str(m),
                pos=vec(center),
                fullinertia=vec(J[[0, 1, 2, 0, 0, 1], [0, 1, 2, 1, 2, 2]]),
            )
            # Conservative rectangular envelope of metal and the short installed
            # jacket witnesses. The flexible spans lie outside this screen.
            ET.SubElement(
                body,
                "geom",
                name=f"clamp-box-{axis}",
                type="box",
                pos="0 .0565 .066",
                size=".0621 .0206 .0131",
                mass="0",
                contype="0",
                conaffinity="0",
            )
        changed = ET.tostring(root, encoding="unicode")
        role = "workcell" if 'name="tool-mouth"' in xml else "registration"
        self.built_scenes[role] = sha256(changed.encode()).hexdigest()
        return changed

    def configure(self, plant):
        super().configure(plant)
        model = plant.model
        ids = [model.body(f"power-clamp-{i}").id for i in range(1, 5)]
        self.clamp_station_mass_kg = float(model.body_mass[ids[0]])
        np.testing.assert_allclose(
            model.body_mass[ids],
            json.loads(self.clamp_geometry.read_bytes())["mass_kg"],
            atol=1e-12,
        )
        if self.paired_light:
            base_guide = plant.guide_for

            def guide_for(station):
                guide = base_guide(station)
                if station != "light":
                    return guide
                compliance = 1.0 / guide.stiffness_n_mm
                return replace(guide, compliance_yz_mm_n=(compliance, 0, compliance))

            plant.guide_for = guide_for
        extra = pairs_for(model)
        self.clamp_pairs = len(extra)
        plant.clearance_pairs = np.vstack([plant.clearance_pairs, extra])
        a, b = extra.T
        bound = model.geom_rbound
        table = model.geom("table").id
        radii = np.where(
            (a == table) | (b == table),
            np.inf,
            (bound[a] + bound[b] + 0.1 + 1e-10) ** 2,
        )
        plant.clearance_radius_sq = np.r_[plant.clearance_radius_sq, radii]


def setup(paired_light=False):
    return ClampedMount(
        2, 170, branch_k_nm_rad=1.2, root_neutral_deg=15, paired_light=paired_light
    )


async def acquire(folder, paired_light=False):
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("Unexpected microscope model")
    folder.mkdir(parents=True, exist_ok=False)
    mount = setup(paired_light)
    evidence = dict(
        case=CASE,
        state="started",
        started_at=datetime.now(timezone.utc).isoformat(),
        base_cable_identity=WiredLayout.read(LAYOUT).identity,
        model_sha256=acceptance.CHECKPOINT,
        sources={
            p.name: acceptance.digest(p)
            for p in [*PROVENANCE, GEOMETRY, OUT / "clamp.step"]
        },
    )
    acceptance.save(folder / "installation.json", evidence)
    token = INSTALLATION.set(mount)
    try:
        evidence["capture"] = await acceptance.run_case(
            CASE, folder, inspection_type=SteppedInspection
        )
        evidence["state"] = "acquired"
    except BaseException as exc:
        evidence.update(state="interrupted", error=type(exc).__name__)
        raise
    finally:
        INSTALLATION.reset(token)
        evidence.update(
            ended_at=datetime.now(timezone.utc).isoformat(), mount=asdict(mount)
        )
        acceptance.save(folder / "installation.json", evidence)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--paired-light", action="store_true")
    args = p.parse_args()
    asyncio.run(acquire(args.output.resolve(), args.paired_light))
