"""Commission the revised pickup arm and operate an optically graded microscope through HMS."""

import argparse
import asyncio
from pathlib import Path

from assembly_scan.fixture import Fixture
from assembly_scan.reader import Commissioning
from assembly_scan.range_microscope import held
from assembly_scan.scan_motion.carriage_shaft_trial import (
    BeadTransmission,
    FocusTransmission,
)
from assembly_scan.scan_motion.carriage_portal import OUT as PORTAL, read
from kit import Layout, POST_MOUNT
from pickup_trial import RecordedRack, run, LAYOUT
import rack_autofocus
import rack_bead_focus


async def trial(args):
    layout = Layout.read(args.layout)
    if layout.joint_mount != POST_MOUNT:
        raise ValueError("expected the male-ended joint mount")
    args.output.mkdir(parents=True, exist_ok=False)
    if args.legacy_enrollment:
        previous = Fixture(Layout.read(LAYOUT), args.output / "assembly-scan")
        previous.guard.require()
        guard = Commissioning(
            layout, previous.root / "initial", previous.contact, previous.installation
        )
        args.local_model = args.model
        return await held(
            args, layout, guard, reason_prefix="invalid installation enrollment"
        )
    fixture = Fixture(layout, args.output / "assembly-scan")
    fixture.guard.require()
    recorded = args.specimen == "bead"
    driver = rack_bead_focus if recorded else rack_autofocus
    rig = BeadTransmission if recorded else FocusTransmission
    route = PORTAL / "acquisition/routing.json"

    def bench(*a, **kw):
        optics = {"field": "reverse-focus"} if recorded else {"stimulus": "nominal"}
        return rig(
            *a,
            **kw,
            **optics,
            drag_scale=4 if recorded else 1,
            missing_pin=None,
            route_file=route,
        )

    def rack(*a, **kw):
        return RecordedRack(*a, **kw, stations=read(route)["stations"])

    return await run(
        args,
        assembly_scan=fixture.guard,
        rack_factory=rack,
        rig_factory=bench,
        operator_type=rack_autofocus.CameraFirst,
        inspection_agent=driver.agent,
        inspection_criteria=driver.grade,
        motion_verifier=rack_bead_focus.replay if recorded else None,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("layout", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--legacy-enrollment", action="store_true")
    p.add_argument("--specimen", choices=("ring", "bead"), default="ring")
    p.add_argument("--model", default="qwen3:4b-instruct-2507-q8_0")
    p.set_defaults(
        slide="holdout", jam=None, stream_turns=True, revisit=False, live=False
    )
    raise SystemExit(0 if asyncio.run(trial(p.parse_args())) else 1)
