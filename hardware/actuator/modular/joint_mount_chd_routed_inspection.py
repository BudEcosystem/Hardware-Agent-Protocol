"""March a real model's device previews against the microscope fixtures and a camera stand."""

import argparse
from hashlib import sha256
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import xml.etree.ElementTree as ET

import mujoco
import numpy as np

from joint_mount_chd_clamped_microscope import (
    CASE,
    GEOMETRY,
    INSTALLATION,
    PROVENANCE,
    ClampedMount,
    SteppedInspection,
    acceptance,
    model_digest,
)
from joint_mount_chd_swept_cable import (
    BASE,
    BLOCK,
    DEST,
    SELECTED,
    chain,
    envelopes,
    fixture_boxes,
    fixture_bound,
    local_boxes,
)
from kit import Layout


def compiled_digest(model):
    """Pin installed geometry, joint mechanics, actuator limits and the world gravity."""
    digest = sha256(model.names)
    fields = (
        "body_parentid",
        "body_pos",
        "body_quat",
        "body_mass",
        "body_ipos",
        "body_iquat",
        "body_inertia",
        "geom_bodyid",
        "geom_type",
        "geom_size",
        "geom_pos",
        "geom_quat",
        "geom_contype",
        "geom_conaffinity",
        "site_bodyid",
        "site_pos",
        "site_quat",
        "jnt_bodyid",
        "jnt_type",
        "jnt_axis",
        "jnt_pos",
        "jnt_range",
        "dof_armature",
        "dof_damping",
        "actuator_trnid",
        "actuator_gear",
        "actuator_ctrlrange",
    )
    for name in fields:
        data = np.asarray(getattr(model, name))
        digest.update(name.encode())
        digest.update(np.asarray(data.shape, dtype="<i8").tobytes())
        digest.update(data.astype(data.dtype.newbyteorder("<"), copy=False).tobytes())
    digest.update(
        np.asarray([model.opt.timestep, *model.opt.gravity], dtype="<f8").tobytes()
    )
    return digest.hexdigest()


@dataclass
class RoutedMount(ClampedMount):
    clocks: tuple = (0, 0, 0, 180)
    stand_height_mm: float = 150.0
    stand_x_mm: float = 276.0
    stand_y_mm: float = 500.0
    cable_checks: list = field(default_factory=list)

    def mass_scene(self, xml, layout):
        root = ET.fromstring(super().mass_scene(xml, layout))
        if root.find(".//geom[@name='tool-mouth']") is not None:
            h = self.stand_height_mm / 2000
            ET.SubElement(
                root.find("worldbody"),
                "geom",
                name="camera-stand",
                type="box",
                pos=f"{self.stand_x_mm / 1000} {self.stand_y_mm / 1000} {h}",
                size=f".006 .006 {h}",
                contype="0",
                conaffinity="0",
            )
        scene = ET.tostring(root, encoding="unicode")
        role = (
            "workcell"
            if root.find(".//geom[@name='camera-stand']") is not None
            else "registration"
        )
        self.built_scenes[role] = sha256(scene.encode()).hexdigest()
        return scene

    def configure(self, plant):
        super().configure(plant)
        model = plant.model
        self.built_scenes["compiled_workcell"] = compiled_digest(model)
        scene = mujoco.MjData(model)
        mujoco.mj_forward(model, scene)
        fixtures = fixture_boxes(model, scene)
        assert len(fixtures) == 25
        stand = model.geom("camera-stand").id
        # Run the regular rigid arm-to-furniture checks against the added post too.
        extra = np.array(
            [(i, stand) for i in range(model.ngeom) if model.geom_bodyid[i] != 0]
        )
        plant.clearance_pairs = np.vstack([plant.clearance_pairs, extra])
        a, b = extra.T
        plant.clearance_radius_sq = np.r_[
            plant.clearance_radius_sq,
            (model.geom_rbound[a] + model.geom_rbound[b] + 0.1000000001) ** 2,
        ]
        kit = Layout.read(BASE / "layout.json")
        native_screen, native_segment = plant.screen, plant.drive_segment
        samples = None

        def screen(d, static):
            native_screen(d, static)
            if samples is not None:
                samples.append(plant.observed.qpos.copy())

        def segment(name, start, end, *args, **kwargs):
            nonlocal samples
            samples = []
            try:
                result = native_segment(name, start, end, *args, **kwargs)
                q = np.array(samples)
            finally:
                samples = None
            if len(q) == 0:
                raise ValueError("missing routed cable preview samples")
            ids = np.pad(np.arange(len(q)), (0, (-len(q)) % BLOCK), mode="edge")
            uq, ix = np.unique(q[ids, 2], return_inverse=True)
            p, r = envelopes(uq)
            source = chain(kit, q[ids])["8-fixed"]
            low, high, rad = local_boxes(
                p[ix], r[ix], source, np.broadcast_to(np.eye(4), source.shape), BLOCK
            )
            cases = [("table", low[:, :, 2] - rad)]
            cases.extend(
                (f["name"], fixture_bound(low, high, rad, f)) for f in fixtures
            )
            obj, gaps = min(cases, key=lambda item: item[1].min())
            n, k = np.unravel_index(gaps.argmin(), gaps.shape)
            window = ids.reshape(-1, BLOCK)[n]
            gap = float(gaps[n, k])
            self.cable_checks.append(
                dict(
                    kind=name,
                    samples=len(q),
                    obstacle=obj,
                    lower_mm=gap,
                    slice=int(k),
                    window_load_deg=np.rad2deg(q[window]).tolist() if gap <= 0 else [],
                )
            )
            if gap <= 0:
                raise ValueError(
                    f"distal power cable clearance to {obj} is unproved ({gap:.2f} mm bound)"
                )
            return result

        plant.screen = screen
        plant.drive_segment = segment


async def run(height, folder, x, y):
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("microscope checkpoint unavailable")
    folder.mkdir(exist_ok=False, parents=True)
    mount = RoutedMount(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=height,
        stand_x_mm=x,
        stand_y_mm=y,
    )
    here = Path(__file__).parent
    rec = dict(
        started_at=datetime.now(timezone.utc).isoformat(),
        case=CASE,
        state="started",
        model_sha256=acceptance.CHECKPOINT,
        route=asdict(SELECTED),
        sources={
            p.name: acceptance.digest(p)
            for p in [
                *PROVENANCE,
                GEOMETRY,
                Path(__file__),
                here / "joint_mount_chd_swept_cable.py",
                here / "joint_mount_chd_distal_cable.py",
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
    cli.add_argument("directory")
    cli.add_argument("--x", type=float, default=276.0)
    cli.add_argument("--y", type=float, default=500.0)
    args = cli.parse_args()
    asyncio.run(run(args.height, DEST / args.directory, args.x, args.y))
