"""Repeat commissioning after a pre-motor depth check and an independent rail installation."""

import argparse
import asyncio
from pathlib import Path
from types import SimpleNamespace

from assembly_scan.fixture import Fixture
from assembly_scan.range_microscope import held
from assembly_scan.scan_motion.carriage_rail_survey import (
    fixture as rail_plant,
    prepare as survey,
)
from joint_mount_commission import (
    BUILD,
    OUT as BASELINE,
    prepare,
    acquire,
    audit_scan,
    microscope,
    read,
)
from joint_mount_depth import incoming
from kit import Layout

OUT = BUILD / "depth-check/commissioning"
MESH = BUILD / "scanner-route/scene.npz"


def start(out=OUT):
    layout = Layout.read(BUILD / "layout.json")
    measurement = incoming(layout, read(BUILD / "depth-check/fit.json"))
    prepare(out, incoming_depth=measurement)
    plant = rail_plant([3.0, -4.0, 2.0, -3.0], seed=895)
    plant["installation"] = "post-mount-second-installation"
    survey(MESH, out / "survey", installed_plant=plant)
    acquire(MESH, out, out / "survey")


async def fault(mode, model, out=OUT):
    root = out.parent / mode
    root.mkdir(exist_ok=False)
    layout = Layout.read(BUILD / "layout.json")
    measurement = incoming(
        layout, read(BUILD / "depth-check/fit.json"), short=mode == "short-post"
    )
    if mode == "stale-post-record":
        other = read(out / "installation/post-depth.json")
        measurement = (measurement[0], other)
    f = Fixture(layout, root / "installation", post_depth=measurement)
    if f.guard.receipt is not None:
        raise ValueError("defective build was admitted")
    args = SimpleNamespace(output=root, local_model=model, slide="holdout")
    return await held(
        args,
        layout,
        f.guard,
        reason_prefix="outside inspection interval"
        if mode == "short-post"
        else "different build",
    )


async def wrong_handoff(mode, model, out=OUT, previous=BASELINE):
    from joint_mount_commission import mounted, witness
    from assembly_scan.scan_motion.carriage_camera_release import ScannerCommissioning

    root = out / mode
    root.mkdir(exist_ok=False)
    setup = mounted(MESH, out)
    source = previous if mode == "foreign-epoch" else out
    batch = source / "acquisition"
    pin = (source / "enrollment-pin.txt").read_text().strip()
    contact = root / "rail-contact.json"
    witness(contact, previous / "acquisition" if mode == "other-rails" else batch)
    guard = ScannerCommissioning(
        setup.layout, MESH, batch, pin, rail_contact=contact, mounted=setup
    )
    args = SimpleNamespace(output=root, local_model=model, slide="holdout")
    return await held(
        args,
        setup.layout,
        guard,
        reason_prefix="another installation"
        if mode == "other-rails"
        else "scanner enrollment no longer matches installation",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "mode",
        choices=(
            "start",
            "verify",
            "ring-holdout",
            "bead",
            "short-post",
            "stale-post-record",
            "foreign-epoch",
            "other-rails",
        ),
    )
    p.add_argument("--pin")
    p.add_argument("--output", type=Path, default=OUT)
    p.add_argument("--baseline", type=Path, default=BASELINE)
    p.add_argument("--model", default="qwen3:4b-instruct-2507-q8_0")
    a = p.parse_args()
    if a.mode == "start":
        start(a.output)
    elif a.mode in ("foreign-epoch", "other-rails"):
        raise SystemExit(
            0
            if asyncio.run(wrong_handoff(a.mode, a.model, a.output, a.baseline))
            else 1
        )
    elif a.mode in ("short-post", "stale-post-record"):
        raise SystemExit(0 if asyncio.run(fault(a.mode, a.model, a.output)) else 1)
    else:
        if not a.pin:
            p.error("the new pre-acquisition pin is required")
        if a.mode == "verify":
            audit_scan(MESH, a.pin, a.output)
        else:
            raise SystemExit(
                0
                if asyncio.run(microscope(a.mode, MESH, a.pin, a.model, a.output))
                else 1
            )
