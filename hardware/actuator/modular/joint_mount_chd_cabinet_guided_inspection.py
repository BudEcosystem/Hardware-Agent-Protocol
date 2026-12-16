"""Admit a microscope installation only if the supported cable sensitivity cases clear it."""

import argparse
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import xml.etree.ElementTree as ET
import json

import mujoco
import numpy as np
from joint_mount_chd_cabinet import ROOT, LANES, JACKET_MM
from joint_mount_chd_cabinet_elastic import mesh
from joint_mount_chd_cabinet_guide import DEST, route, landmarks
from joint_mount_chd_cabinet_inspection import (
    CabinetMount,
    SOURCES as BASE_SOURCES,
    survey,
)
from joint_mount_chd_root_fixture import segment_box_distance
from joint_mount_chd_swept_cable import fixture_boxes, fixture_bound
from joint_mount_chd_root_cable import LEADS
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
    *BASE_SOURCES,
    Path(__file__),
    *(
        HERE / (name + ".py")
        for name in (
            "joint_mount_chd_cabinet_elastic",
            "joint_mount_chd_cabinet_guide",
            "joint_mount_chd_cabinet_guide_study",
        )
    ),
    *(
        DEST / name
        for name in (
            "guided-elastic.json",
            "guided-curves.npz",
            "bend-support.step",
            "support-check.json",
        )
    ),
]


def shape_check(model, directory=DEST, jacket_mm=JACKET_MM):
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    fixtures = fixture_boxes(model, data)
    ds, _, _ = mesh(80, route)
    rows = json.loads((directory / "guided-elastic.json").read_bytes())
    refs = {
        f"{r['natural_shape'] == 'formed'}-{r['EI_Nm2']}-{r['free_delta_mm']}": r
        for r in rows
        if r["n"] == 80
    }
    first_end = round(np.argmin(abs(np.cumsum(ds) - route(0)[0].length * 0.001))) + 1
    worst = {}
    with np.load(directory / "guided-curves.npz") as curves:
        for key, r in refs.items():
            p = curves[key] * [-1000, 1000]
            length = ds.copy() * 1000
            length[first_end:] *= 1 + r["free_delta_mm"] / length[first_end:].sum()
            rad = jacket_mm / 2 + length**2 / (8 * r["min_bend_radius_mm"])
            for lane, y in enumerate(LANES, 1):
                xyz = np.c_[p[:, 0], np.full(len(p), y), p[:, 1]]
                a, b = xyz[:-1], xyz[1:]

                def record(name, gap):
                    idx = gap.argmin()
                    if name not in worst or gap[idx] < worst[name]["mm"]:
                        worst[name] = dict(
                            mm=float(gap[idx]), lane=lane, case=key, element=int(idx)
                        )

                record("table", np.minimum(a[:, 2], b[:, 2]) - rad)
                for o in fixtures:
                    c = np.asarray(o["center"])
                    rot = np.asarray(o["axes"])
                    half = np.asarray(o["half"])
                    # The whole-curve bounding box rejects distant fixtures before chord refinement.
                    pa, pb = (a - c) @ rot, (b - c) @ rot
                    broad = (
                        np.linalg.norm(
                            np.maximum(
                                np.maximum(
                                    np.minimum(pa, pb) - half,
                                    -half - np.maximum(pa, pb),
                                ),
                                0,
                            ),
                            axis=1,
                        )
                        - rad
                    )
                    if o["name"] in worst and broad.min() >= worst[o["name"]]["mm"]:
                        continue
                    record(o["name"], segment_box_distance(pa, pb, half) - rad)
    low = data.site_xpos[model.site("bend-support-low").id] * 1000
    high = data.site_xpos[model.site("bend-support-high").id] * 1000
    support = {o["name"]: float(fixture_bound(low, high, 0.0, o)) for o in fixtures}
    # The bracket foot is intentionally seated on its Z0 landing.
    assert abs(low[2]) < 1e-5
    minimum = min(*support.values(), *(v["mm"] for v in worst.values()))
    return dict(
        accepted=minimum > 0,
        minimum_mm=minimum,
        shape_cases=len(refs),
        wire_fixture_bounds=worst,
        support_fixture_bounds_mm=support,
    )


@dataclass
class GuidedMount(CabinetMount):
    curves_directory = DEST
    jacket_mm = JACKET_MM
    elastic_survey: dict = field(default_factory=dict)

    def mass_scene(self, xml, layout):
        scene = ET.fromstring(super().mass_scene(xml, layout))
        world = scene.find("worldbody")
        if scene.find(".//geom[@name='camera-stand']") is None:
            return ET.tostring(scene, encoding="unicode")
        for name, pt in landmarks():
            world.find(f"site[@name='{name}']").set(
                "pos", " ".join(f"{x / 1000:.15g}" for x in pt)
            )
        for suffix, pt in [("low", [-150, -58, 0]), ("high", [-59, 31, 57])]:
            ET.SubElement(
                world,
                "site",
                type="sphere",
                name="bend-support-" + suffix,
                pos=" ".join(str(x / 1000) for x in pt),
                size=".001",
                rgba=".6 .5 .1 .3",
                group="4",
            )
        out = ET.tostring(scene, encoding="unicode")
        self.built_scenes["workcell"] = sha256(out.encode()).hexdigest()
        return out

    def configure(self, plant):
        super().configure(plant)
        self.elastic_survey = shape_check(
            plant.model, self.curves_directory, self.jacket_mm
        )
        if not self.elastic_survey["accepted"]:
            raise ValueError(
                "relaxed cabinet lead or bend support intersects surveyed workcell"
            )


def compiled(mount):
    ref = json.loads((ROOT / "raised-clear" / CASE / "result.json").read_bytes())
    xml, _ = candidate_scene(CandidateLayout.read(LAYOUT), ref["station_angles_deg"])
    model = mujoco.MjModel.from_xml_string(xml)
    model.opt.gravity[:] = mount.gravity
    return model


async def run(name, height):
    folder = DEST / name
    folder.mkdir(exist_ok=False)
    mount = GuidedMount(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=height,
    )
    rec = dict(
        started_at=datetime.now(timezone.utc).isoformat(),
        state="started",
        case=CASE,
        leads=[asdict(v) for v in LEADS],
        model_sha256=acceptance.CHECKPOINT,
        sources={p.name: acceptance.digest(p) for p in SOURCES},
    )
    token = INSTALLATION.set(mount)
    try:
        model = compiled(mount)
        rec.update(preflight=survey(model), elastic_preflight=shape_check(model))
        if not (rec["preflight"]["accepted"] and rec["elastic_preflight"]["accepted"]):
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
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("name")
    p.add_argument("height", type=float)
    a = p.parse_args()
    asyncio.run(run(a.name, a.height))
