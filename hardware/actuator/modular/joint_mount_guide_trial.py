"""Run a real microscope agent on the separate guided bench through the public HMS client."""

import argparse
import asyncio
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import mujoco
import numpy as np

from assembly_scan.scan_motion.carriage_camera_installation import guarded_rack
from assembly_scan.scan_motion.carriage_shaft_trial import (
    FocusTransmission,
    BeadTransmission,
)
from rack_autofocus import after_commissioning
import rack_bead_focus
from joint_mount_chd_layout import installed_mass_scene
from joint_mount_guide_contact import Guide
from joint_mount_guide_study import OUT
from joint_mount_motion import BUILD
from joint_mount_retention_hms import cli_choice
from joint_mount_socket_trial import simulate_contacts
from pickup_dimensions import HEIGHT, RADIUS
from pickup_rack import fixture_scene, radial, world_point
from pickup_trial import run
from rack_autofocus import CameraFirst, agent, grade
from twin import vec


def guides(layout, stations):
    original, groups = fixture_scene(layout, stations)
    xml = ET.fromstring(installed_mass_scene(original, layout))
    world = xml.find("worldbody")
    # Single conservative envelope per fixture includes fastener heads. The
    # journal/stem can enter the intended port only during a coaxial approach.
    for name, angle in stations.items():
        ET.SubElement(
            world,
            "geom",
            name="guide-" + name,
            type="box",
            size=".015 .024 .017",
            pos=vec(world_point(angle, RADIUS - 15, HEIGHT) / 1000),
            euler=f"0 0 {angle}",
            mass="0",
            contype="0",
            conaffinity="0",
        )
    return ET.tostring(xml, encoding="unicode"), groups


def guided_geometry(base, scene=guides):
    class Bench(base):
        station_scene = staticmethod(scene)

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            moving = [
                i
                for i in range(self.model.ngeom)
                if self.model.geom(i).name.startswith(("m", "tool-"))
            ]
            self.guide_names = {
                self.model.geom("guide-" + name).id: name for name in self.stations
            }
            self.guide_pairs = np.array(
                [(a, g) for a in moving for g in self.guide_names]
            )
            self.ranges = self.range_squared(self.guide_pairs)
            self.small = {self.model.geom(n).id for n in ("tool-mouth", "tool-stem")}
            self.minimum_other_mm = 5.0

        def screen(self, d, static):
            super().screen(d, static)
            for a, g in self.nearby(d, self.guide_pairs, self.ranges):
                if a in self.small:
                    angle = self.stations[self.guide_names[g]]
                    axis = radial(angle)
                    line_error = np.linalg.norm(
                        np.cross(
                            world_point(angle, RADIUS, HEIGHT)
                            - d.site("tcp").xpos * 1000,
                            axis,
                        )
                    )
                    if line_error < 0.25 and d.site("tcp").xmat.reshape(3, 3)[
                        :, 2
                    ] @ axis > np.cos(np.radians(0.25)):
                        continue
                gap = (
                    mujoco.mj_geomDistance(self.model, d, int(a), int(g), 0.005, None)
                    * 1000
                )
                self.minimum_other_mm = min(self.minimum_other_mm, gap)
                if gap < 2:
                    raise ValueError(
                        f"guide clearance {gap:.3f} mm at {self.model.geom(a).name}"
                    )

    return Bench


def guided_factory(batch, observed, soft):
    base = guarded_rack(BUILD / "scanner-route/scene.npz", batch)
    return simulate_contacts(
        guided_geometry(base),
        observed,
        True,
        guide_for=lambda n: Guide(stiffness_n_mm=25 if soft and n == "focus" else 100),
    )


async def exercise(folder, soft, model, *, signed=False, bead=False):
    batch = BUILD / "depth-check/commissioning/acquisition"
    sidecar = dict(
        fixture="engineering simulation of removable guide stations",
        input_arm=sha256((BUILD / "layout.json").read_bytes()).hexdigest(),
        reference_scan_for_obstacle_geometry_only=sha256(
            (batch / "enrollment.json").read_bytes()
        ).hexdigest(),
        guide_step=sha256((OUT / "guided-station.step").read_bytes()).hexdigest(),
        focus_stiffness_n_mm=25 if soft else 100,
    )
    folder.mkdir(parents=True, exist_ok=False)
    guard = None
    if signed:
        from joint_mount_guide_enrollment import DEST, BASE, MESH, check_installed
        from joint_mount_commission import mounted, witness
        from assembly_scan.scan_motion.carriage_camera_release import (
            ScannerCommissioning,
        )

        full = DEST / "acquisition"
        count = check_installed(full)
        pin = (DEST / "enrollment-pin.txt").read_text().strip()
        reference = json.loads((OUT / "step-to-mesh.json").read_bytes())
        if (
            reference["step"] != sidecar["guide_step"]
            or reference["mesh"]
            != sha256((OUT / "station-mesh.npz").read_bytes()).hexdigest()
            or count != 32
        ):
            raise ValueError("installed guide triangles differ from the checked STEP")
        rail = folder / "rail-contact.json"
        witness(rail, full)
        setup = mounted(MESH, BASE)
        guard = ScannerCommissioning(
            setup.layout,
            MESH,
            full,
            pin,
            json.loads((full / "fixture.json").read_bytes())["stations"],
            rail_contact=rail,
            mounted=setup,
        )
        guard.require()
        sidecar["guided_scanner_enrollment"] = pin
    (folder / "fixture.json").write_text(json.dumps(sidecar, indent=2) + "\n")
    records = []
    trial_args = SimpleNamespace(
        layout=BUILD / "layout.json",
        output=folder,
        slide="holdout",
        stream_turns=True,
        jam=None,
        live=False,
        revisit=False,
        model=model,
    )

    def criteria(result, rig, captures):
        if not soft:
            grade_optics = rack_bead_focus.grade if bead else grade
            return grade_optics(result, rig, captures) and all(
                r["admitted"] for r in records
            )
        last = result["arm_moves"][-1]
        return (
            result["answer"]["outcome"] == "unresolved"
            and last["state"] == "failed"
            and last["phase"] == "insert focus"
            and last["error"]["mayHaveActed"] is False
            and "loaded pickup alignment" in last["error"]["message"]
            and records[-1]["admitted"] is False
            and rig.dials()["focus"] == 0
        )

    rack = guided_factory(batch, records, soft)
    benches = []

    def create(*a, **kw):
        twin = rack(*a, **kw)
        benches.append(twin)
        return twin

    def optics(*args, **kw):
        make = BeadTransmission if bead else FocusTransmission
        options = dict(field="reverse-focus") if bead else dict(stimulus="nominal")
        rig = make(
            *args,
            **kw,
            **options,
            drag_scale=4 if bead else 1,
            missing_pin=None,
            route_file=batch / "routing.json",
        )
        return after_commissioning(rig, guard) if guard else rig

    try:
        return await run(
            trial_args,
            assembly_scan=guard,
            rig_factory=optics,
            motion_verifier=rack_bead_focus.replay if bead else None,
            operator_type=CameraFirst,
            rack_factory=create,
            inspection_agent=partial(
                rack_bead_focus.agent if bead else agent, decision=cli_choice
            ),
            inspection_criteria=criteria,
        )
    finally:
        (folder / "guide-observations.json").write_text(
            json.dumps(
                dict(
                    contacts=records,
                    other_clearance_mm_capped_at_5=benches[0].minimum_other_mm
                    if benches
                    else None,
                ),
                indent=2,
            )
            + "\n"
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--soft-focus", action="store_true")
    p.add_argument("--model", default="claude-sonnet-5-5")
    p.add_argument("--signed", action="store_true")
    p.add_argument("--bead", action="store_true")
    a = p.parse_args()
    raise SystemExit(
        0
        if asyncio.run(
            exercise(a.out, a.soft_focus, a.model, signed=a.signed, bead=a.bead)
        )
        else 1
    )
