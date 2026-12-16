"""Acquire independent service and scanner observations for the assembled CHD bench."""

import argparse
import json
from pathlib import Path
import tempfile
import numpy as np
from assembly_scan.tracker_fixture import Bench, prepare_tracked
from assembly_scan.reader import Commissioning
from assembly_scan.scan_motion.reader import SUPPORT
from assembly_scan.scan_motion.carriage_camera_release import (
    HEAD,
    MountedRack,
    capture,
    verify,
    save,
)
from joint_mount_chd_layout import CandidateLayout, OUT, digest
from joint_mount_chd_scan import prepare as rebuild
from joint_mount_guide_enrollment import DEST, check_installed
from seam_service_trial import assess

SIM = OUT / "simulation"
COMM = SIM / "commissioning"
MESH = SIM / "scanner/scene.npz"


def setup():
    layout = CandidateLayout.read(SIM / "13000/layout.json")
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "candidate.npz"
        rebuild(layout, file)
        with np.load(file) as generated, np.load(MESH) as scanned:
            if set(generated) != set(scanned) or any(
                not np.array_equal(generated[k], scanned[k]) for k in generated
            ):
                raise ValueError("scanner scene differs from configured CHD geometry")
    return MountedRack(layout, COMM / "installation")


def service():
    rack = setup()
    layout = rack.layout
    plan = json.loads((SIM / "service.json").read_bytes())
    if not assess(plan, layout, layout.identity, [0] * layout.axes, [])["proceed"]:
        raise ValueError("CHD fastener assembly paths did not pass")
    program = json.loads((SIM / "scanner/service-program.json").read_bytes())
    if program["assembly"] != layout.identity:
        raise ValueError("service controller program and installed arm differ")
    registered = SUPPORT / "enrolled" / (layout.identity + ".json")
    registered.parent.mkdir(exist_ok=True)
    if registered.exists() and json.loads(registered.read_bytes()) != program:
        previous = json.loads(registered.read_bytes())
        archive = SIM / "previous-service/installation/refitted/scanner.json"
        if not archive.is_file():
            raise ValueError("unrecognized existing service route")
        refusal = json.loads(archive.read_bytes())
        if refusal.get("interlock", {}).get(
            "cause"
        ) != "scanner support clearance" or refusal["program"] != digest(registered):
            raise ValueError("previous service route has no matching refusal")
        save(registered.with_name(refusal["program"] + ".json"), previous)
    with tempfile.NamedTemporaryFile(dir=registered.parent, delete=False) as t:
        pending = Path(t.name)
    try:
        save(pending, program)
        pending.replace(registered)
    finally:
        pending.unlink(missing_ok=True)
    COMM.mkdir(exist_ok=False)
    save(COMM / "scanner-program.json", program)
    survey = json.loads((SIM / "scanner/service-views.json").read_bytes())
    angles = {s["station"]: s["pair"]["angles"] for s in survey["stations"]}
    bench = Bench(layout, plan)
    fixture, frames = prepare_tracked(
        layout,
        rack.installation,
        "range-pickup-collar-seat-stock-socket-clock-supported-relocated-intact",
        bench,
        edge_angles=angles,
        support_survey=survey,
    )
    guard = Commissioning(layout, frames, fixture.contact, fixture.installation)
    guard.require()
    save(COMM / "driver-receipt.json", guard.receipt)
    print("fresh CHD service inspection", layout.identity, flush=True)


def scanner():
    rack = setup()
    screen = json.loads((SIM / "scanner/screen.json").read_bytes())
    program = SIM / "scanner/rail/program.json"
    correction = json.loads((SIM / "scanner/route-repair.json").read_bytes())
    source = DEST / "acquisition"
    if (
        correction["program"] != digest(program)
        or correction["source"] != digest(source / "program.json")
        or correction["scene_sha256"] != digest(MESH)
        or screen["assembly"] != rack.layout.identity
        or screen["scene_sha256"] != digest(MESH)
        or screen["complete_stations"] != 40
        or screen["failures"]
    ):
        raise ValueError("candidate scanner route requires repair")
    out = COMM / "acquisition"
    pin = COMM / "enrollment-pin.txt"
    if check_installed(source) != 32:
        raise ValueError("guide installation changed")
    capture(
        MESH,
        out,
        program,
        HEAD / "station-angles.json",
        source,
        source / "portal.json",
        SIM / "scanner/rail",
        mounted=rack,
        pin_record=pin,
    )
    result = verify(MESH, out, pin.read_text().strip(), repeat_sweep=True, mounted=rack)
    save(COMM / "readback.json", result)
    print(
        "CHD acquisition and independent replay", result["accepted_images"], flush=True
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=("service", "scanner"))
    phase = p.parse_args().phase
    (service if phase == "service" else scanner)()
