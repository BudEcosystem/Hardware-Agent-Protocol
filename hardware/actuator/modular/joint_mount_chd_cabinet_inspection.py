"""Commission fixed cabinet cables against the compiled microscope installation before motion."""

import argparse
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import mujoco
import numpy as np
from joint_mount_chd_cabinet import DEST, ROOT, LANES, JACKET_MM, route
from joint_mount_chd_cabinet_clearance import PANEL_HIGH, PANEL_LOW
from joint_mount_chd_root_inspection import RootMount, SOURCES as ROOT_SOURCES
from joint_mount_chd_root_cable import LEADS
from joint_mount_chd_root_fixture import segment_box_distance
from joint_mount_chd_swept_cable import fixture_boxes, fixture_bound
from joint_mount_chd_routed_inspection import compiled_digest
from joint_mount_chd_clamped_microscope import (
    CASE,
    INSTALLATION,
    LAYOUT,
    SteppedInspection,
    acceptance,
    model_digest,
)
from joint_mount_chd_loop_verify import CandidateLayout, candidate_scene

HERE = Path(__file__).parent
SOURCES = [
    *ROOT_SOURCES,
    Path(__file__),
    HERE / "joint_mount_chd_cabinet.py",
    HERE / "joint_mount_chd_cabinet_clearance.py",
    DEST / "route.json",
    DEST / "native-fit.json",
    DEST / "assembled-feedthrough.step",
]


def landmarks():
    for lane, y in enumerate(LANES, 1):
        for i, edge in enumerate(route(y)):
            for j, pt in enumerate(edge.at([0.0, 0.5, 1.0])):
                yield f"cabinet-lead-{lane}-{i}-{j}", pt
    yield "cabinet-panel-low", PANEL_LOW
    yield "cabinet-panel-high", PANEL_HIGH


def from_points(a, m, b, n):
    """Recover the circular segment through its surveyed start, midpoint and end."""
    chord = b - a
    half = np.linalg.norm(chord) / 2
    delta = m - (a + b) / 2
    sag = np.linalg.norm(delta)
    if sag < 1e-8:
        return a[None, :], b[None, :], 0.0
    # The midpoint has equal arc length on either side.
    np.testing.assert_allclose(delta @ chord, 0, atol=1e-6)
    radius = (half * half + sag * sag) / (2 * sag)
    direction = delta / sag
    center = m - radius * direction
    theta = 2 * np.arctan2(sag, half)
    t = np.linspace(-theta, theta, n + 1)[:, None]
    points = center + radius * (np.cos(t) * direction + np.sin(t) * chord / (2 * half))
    np.testing.assert_allclose(points[[0, -1]], [a, b], atol=1e-8)
    return points[:-1], points[1:], 2 * radius * np.sin(theta / (2 * n)) ** 2


def survey(model, divisions=32):
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    fixtures = fixture_boxes(model, data)
    measured = {
        name: data.site_xpos[model.site(name).id].copy() * 1000
        for name, _ in landmarks()
    }
    rows = []
    for lane in range(1, 5):
        best = {}
        for i in range(5):
            names = [f"cabinet-lead-{lane}-{i}-{j}" for j in range(3)]
            a, b, sag = from_points(*(measured[k] for k in names), divisions)
            radii = [float(model.site_size[model.site(k).id, 0] * 1000) for k in names]
            if not np.allclose(radii, JACKET_MM / 2):
                raise ValueError("changed cabinet jacket radius")
            r = max(radii) + sag
            gaps = {"table": float(min(a[:, 2].min(), b[:, 2].min()) - r)}
            for obj in fixtures:
                c = np.asarray(obj["center"])
                axes = np.asarray(obj["axes"])
                gaps[obj["name"]] = float(
                    segment_box_distance(
                        (a - c) @ axes, (b - c) @ axes, np.asarray(obj["half"])
                    ).min()
                    - r
                )
            for key, value in gaps.items():
                if key not in best or value < best[key]:
                    best[key] = value
        rows.append(dict(lane=lane, gaps_mm=best))
    lo, hi = measured["cabinet-panel-low"], measured["cabinet-panel-high"]
    panel = {o["name"]: float(fixture_bound(lo, hi, 0.0, o)) for o in fixtures}
    panel["table"] = float(lo[2])
    minimum = min(*panel.values(), *(min(row["gaps_mm"].values()) for row in rows))
    return dict(
        minimum_mm=minimum,
        accepted=minimum > 0,
        leads=rows,
        panel_mm=panel,
        fixtures=len(fixtures),
        compiled=compiled_digest(model),
    )


@dataclass
class CabinetMount(RootMount):
    stand_x_mm: float = -205.0
    stand_y_mm: float = 5.0
    cabinet_survey: dict = field(default_factory=dict)

    def mass_scene(self, xml, layout):
        scene = ET.fromstring(super().mass_scene(xml, layout))
        if scene.find(".//geom[@name='camera-stand']") is None:
            return ET.tostring(scene, encoding="unicode")
        for name, pt in landmarks():
            ET.SubElement(
                scene.find("worldbody"),
                "site",
                name=name,
                type="sphere",
                pos=" ".join(format(v / 1000, ".15g") for v in pt),
                size=str(JACKET_MM / 2000),
                rgba="0.22 0.38 0.40 0.3",
                group="4",
            )
        output = ET.tostring(scene, encoding="unicode")
        self.built_scenes["workcell"] = sha256(output.encode()).hexdigest()
        return output

    def configure(self, plant):
        super().configure(plant)
        self.cabinet_survey = survey(plant.model)
        if not self.cabinet_survey["accepted"]:
            raise ValueError("cabinet feed or panel intersects the surveyed workcell")


def build_mount(height):
    return CabinetMount(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=height,
    )


def check_mount(mount):
    ref = json.loads((ROOT / "raised-clear" / CASE / "result.json").read_bytes())
    xml, _ = candidate_scene(CandidateLayout.read(LAYOUT), ref["station_angles_deg"])
    model = mujoco.MjModel.from_xml_string(xml)
    model.opt.gravity[:] = mount.gravity
    return survey(model)


async def run(name, height):
    folder = DEST / name
    folder.mkdir(exist_ok=False)
    mount = build_mount(height)
    rec = dict(
        started_at=datetime.now(timezone.utc).isoformat(),
        case=CASE,
        state="started",
        model_sha256=acceptance.CHECKPOINT,
        leads=[asdict(lead) for lead in LEADS],
        sources={p.name: acceptance.digest(p) for p in SOURCES},
    )
    token = INSTALLATION.set(mount)
    try:
        rec["preflight"] = check_mount(mount)
        if not rec["preflight"]["accepted"]:
            rec["state"] = "installation refused"
            return
        if model_digest() != acceptance.CHECKPOINT:
            raise ValueError("microscope checkpoint unavailable")
        acceptance.save(folder / "installation.json", rec)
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
    cli.add_argument("name")
    cli.add_argument("height", type=float)
    a = cli.parse_args()
    asyncio.run(run(a.name, a.height))
