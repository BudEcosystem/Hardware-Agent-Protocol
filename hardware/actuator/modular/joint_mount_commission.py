"""Acquire scanner and pickup commissioning evidence for the revised simulated mount."""

import argparse
import tempfile
import numpy as np
from pathlib import Path
import asyncio
from dataclasses import replace
from types import SimpleNamespace

from assembly_scan.edge_trial import arrangement
from assembly_scan.reader import Commissioning
from assembly_scan.scan_motion.carriage_camera_release import (
    HEAD,
    MountedRack,
    digest,
    capture,
    save,
    verify,
)
from assembly_scan.scan_motion.carriage_portal import OUT as PORTAL
from assembly_scan.scan_motion.carriage_rail_survey import OUT as SURVEY, read
from assembly_scan.tracker_fixture import Bench, prepare_tracked
from kit import Layout, ROOT
from seam_service_trial import assess

BUILD = ROOT / "generated/post-mount"
OUT = BUILD / "commissioning"


def prepare(out=OUT, *, incoming_depth=None):
    layout = Layout.read(BUILD / "layout.json")
    previous, old_plan, _ = arrangement("pickup-rack", campaign="pickup")
    plan = read(BUILD / "service.json")
    if not assess(plan, layout, layout.identity, [0] * layout.axes, [])["proceed"]:
        raise ValueError("revised joint service geometry is unavailable")

    def sites(p):
        return [
            (
                r["seam"],
                r["station"],
                r["receiver"],
                r["kind"],
                r["quarter_turn"],
                r["axis_origin_mm"],
            )
            for r in p["stations"]
        ]

    if sites(plan) != sites(old_plan):
        raise ValueError("scanner stations changed")
    program = read(ROOT / "generated/scanner-positioner/pickup-rack-wrist.json")
    if program["assembly"] != previous.identity:
        raise ValueError("unexpected reference controller program")
    recipe = {**program, "assembly": layout.identity}
    destination = BUILD / "scanner-program.json"
    if destination.exists():
        if read(destination) != recipe:
            raise ValueError(
                "registered revised scanner program differs from controller recipe"
            )
    else:
        with tempfile.NamedTemporaryFile(dir=BUILD, delete=False) as tmp:
            staging = Path(tmp.name)
        try:
            save(staging, recipe)
            staging.replace(destination)
        finally:
            staging.unlink(missing_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    survey = read(ROOT / "generated/scanner-positioner/views-65-wrist.json")
    angles = {s["station"]: s["pair"]["angles"] for s in survey["stations"]}
    bench = Bench(layout, plan)
    f, frames = prepare_tracked(
        layout,
        out / "installation",
        "range-pickup-collar-seat-stock-socket-clock-supported-relocated-intact",
        bench,
        edge_angles=angles,
        post_depth=incoming_depth,
    )
    guard = Commissioning(layout, frames, f.contact, f.installation)
    guard.require()
    save(out / "driver-receipt.json", guard.receipt)


def mounted(mesh, out=OUT):
    from joint_mount_scanner import build_scene

    layout = Layout.read(BUILD / "layout.json")
    fixture = out / "installation"
    # Reconstruct every installed module and fastener from the registered CAD.
    # The master and scanner geometry are separately bound by the scene digest.
    with tempfile.TemporaryDirectory() as tmp:
        reconstructed = Path(tmp) / "scene.npz"
        build_scene(mesh, BUILD, layout, reconstructed)
        with np.load(mesh) as actual, np.load(reconstructed) as expected:
            if set(actual.files) != set(expected.files) or any(
                not np.array_equal(actual[k], expected[k]) for k in expected
            ):
                raise ValueError(
                    "scanner scene does not contain the registered mount geometry"
                )
    if digest(mesh) != read(BUILD / "scanner-route/screen.json")["scene_sha256"]:
        raise ValueError("scanner scene differs from the measured route study")
    config = read(fixture / "installation.json")["driver_witness"]["washer_range"]
    from assembly_scan.collar_reference import MOTION_PROFILE

    if config["profile"] != MOTION_PROFILE or not config["scanner_wrist"]:
        raise ValueError("clocked inspection driver evidence required")
    return MountedRack(layout, fixture)


def acquire(mesh, out=OUT, survey=SURVEY):
    setup = mounted(mesh, out)
    batch = out / "acquisition"
    capture(
        mesh,
        batch,
        survey / "program.json",
        HEAD / "station-angles.json",
        PORTAL / "acquisition",
        PORTAL / "design.json",
        survey,
        mounted=setup,
        pin_record=out / "enrollment-pin.txt",
    )


def audit_scan(mesh, pin, out=OUT):
    result = verify(
        mesh, out / "acquisition", pin, repeat_sweep=True, mounted=mounted(mesh, out)
    )
    save(out / "independent-replay.json", result)


def witness(path, batch):
    from assembly_scan.scan_motion.carriage_rail_survey import live_contact

    live_contact(
        read(batch / "rail-plant.json"), read(batch / "portal.json"), path, shoe=True
    )


async def microscope(
    mode, mesh, pin, model, out=OUT, *, results=None, inspection_agent=None
):
    from assembly_scan.scan_motion.carriage_shaft_trial import trial

    batch = out / "acquisition"
    results = out if results is None else results
    contact = results / (mode + "-rail.json")
    witness(contact, batch)
    args = SimpleNamespace(
        layout=BUILD / "layout.json",
        mesh=mesh,
        batch=batch,
        pin=pin,
        route=batch / "routing.json",
        rail_contact=contact,
        output=results / mode,
        slide="validation" if mode == "ring-validation" else "holdout",
        specimen="bead" if mode == "bead" else "ring",
        model=model,
        field="reverse-focus",
        drag_scale=4 if mode == "bead" else 1,
        missing_pin=None,
        stream_turns=True,
        jam=None,
        revisit=False,
        live=False,
    )
    return await trial(
        args, mounted=mounted(mesh, out), inspection_agent=inspection_agent
    )


async def challenge(mode, mesh, pin, model, out=OUT):
    from assembly_scan.range_microscope import held
    from assembly_scan.scan_motion.carriage_camera_release import ScannerCommissioning
    from shutil import copyfile

    batch = out / "acquisition"
    setup = mounted(mesh, out)
    root = out / mode
    root.mkdir(exist_ok=False)
    contact = root / "rail-contact.json"
    witness(contact, batch)
    if mode == "wrong-batch":
        batch = SURVEY / "acquisition"
        # Even with the genuine earlier scanner pin, the revised rack must refuse it.
        pin = digest(batch / "enrollment.json")
        reason = "scanner enrollment no longer matches installation"
    else:
        replica = root / "installation"
        replica.mkdir()
        for asset in ("refitted", "installation.json", "post-depth.json"):
            if not (setup.installation / asset).exists():
                continue
            (replica / asset).symlink_to((setup.installation / asset).resolve())
        copyfile(setup.installation / "service-contact", replica / "service-contact")
        setup = replace(setup, installation=replica)
        reason = "assembly service epoch changed"
    guard = ScannerCommissioning(
        setup.layout, mesh, batch, pin, rail_contact=contact, mounted=setup
    )
    if mode == "opened-after-park":
        guard.require()
        save(root / "admitted-before-opening.json", guard.receipt)
        (setup.installation / "service-contact").write_text("open\n")
    args = SimpleNamespace(output=root, local_model=model, slide="holdout")
    return await held(args, setup.layout, guard, reason_prefix=reason)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "mode",
        choices=[
            "prepare",
            "capture",
            "verify",
            "ring-validation",
            "ring-holdout",
            "bead",
            "wrong-batch",
            "opened-after-park",
        ],
    )
    p.add_argument("--output", type=Path, default=OUT)
    p.add_argument("--mesh", type=Path, default=BUILD / "scanner-route/scene.npz")
    p.add_argument("--pin")
    p.add_argument("--model", default="qwen3:4b-instruct-2507-q8_0")
    a = p.parse_args()
    if a.mode == "prepare":
        prepare(a.output)
    elif a.mode == "capture":
        acquire(a.mesh, a.output)
    else:
        if not a.pin:
            p.error("the pre-acquisition pin is required")
        if a.mode == "verify":
            audit_scan(a.mesh, a.pin, a.output)
        elif a.mode in ("wrong-batch", "opened-after-park"):
            raise SystemExit(
                0
                if asyncio.run(challenge(a.mode, a.mesh, a.pin, a.model, a.output))
                else 1
            )
        else:
            raise SystemExit(
                0
                if asyncio.run(microscope(a.mode, a.mesh, a.pin, a.model, a.output))
                else 1
            )
