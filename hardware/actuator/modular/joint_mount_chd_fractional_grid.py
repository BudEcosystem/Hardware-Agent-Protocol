"""Index the detector lattice to its measured optical home and approach along a loaded flank."""

import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from bead_volume import SCALE
from joint_mount_chd_fractional_trial import (
    FILE as PRIOR,
    OUT,
    ROOT,
    PhaseInspection,
    installation,
    read,
    digest,
    write_json,
    ReferenceBus,
    Timing,
    SIMULATED_REFERENCE_TRANSPORT,
    ENABLED,
    calibration,
    templates,
    donor_patches,
    selected_inspection,
)
from joint_mount_chd_reference_audit import rate_enrollment
from rack_bead_focus import Inconclusive

FILE = OUT / "grid-enrollment.json"
CASES = {"indexed-offset-bright": "offset-bright", "indexed-offset-dim": "offset-dim"}


def grid_target(dial, scale, shift):
    return (round(scale * dial + shift - 0.5) + 0.5 - shift) / scale


class IndexedInspection(PhaseInspection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.starts = {}
        self.approaches = []

    async def position(self, axis, target):
        if axis not in ("stage_x", "stage_y"):
            return await super().position(axis, target)
        if axis not in self.starts:
            i = ("stage_x", "stage_y").index(axis)
            at = self.sampling["initial"][axis]
            if abs(target - grid_target(at, SCALE[i], 0)) > 1e-8:
                raise Inconclusive("unexpected first detector lattice request")
            correction = self.parked["estimated_shift_px"][i]
            actual = grid_target(at, SCALE[i], correction)
            self.starts[axis] = dict(
                initial_deg=at,
                unshifted_deg=target,
                shift_px=correction,
                corrected_deg=actual,
            )
            target = actual
        if self.dials[axis] > target - 3.5:
            # A short positive command can fall entirely inside the measured
            # reversal interval. Back away, then observe actual downstream travel.
            row = dict(
                axis=axis,
                target_deg=target,
                before_deg=self.dials[axis],
                start=self.last["frame_id"],
            )
            self.approaches.append(row)
            await self.measurement_turn(axis, target - 5, "seat positive stage flank")
            row.update(pose_deg=self.dials[axis], readback=self.last["frame_id"])
            if self.dials[axis] > target - 2:
                raise Inconclusive(
                    "insufficient measured clearance for a positive stage approach"
                )
        return await super().position(axis, target)

    async def inspect(self, model, trace, decision):
        try:
            return await super().inspect(model, trace, decision)
        finally:
            write_json(
                self.folder / "indexed-lattice.json",
                dict(axes=self.starts, approaches=self.approaches),
            )


def frozen():
    file, pin = rate_enrollment("offset-bright")
    assert file == PRIOR
    data = read(file)
    return dict(
        parent=pin,
        cases={
            n: data["cases"][s] | dict(fixture_field="installed-" + n)
            for n, s in CASES.items()
        },
        controllers=data["controllers"] | {Path(__file__).name: digest(Path(__file__))},
        gallery=data["gallery"],
        acceptance="Both original positive cases must now complete at the displaced installation, within original pose, image and load limits.",
    )


async def run(name):
    data = read(FILE)
    pin = digest(FILE)
    assert (
        pin == FILE.with_suffix(".sha256").read_text().strip()
        and {k: v for k, v in data.items() if k != "time"} == frozen()
    )
    folder = ROOT / name
    if folder.exists():
        raise FileExistsError(folder)
    t = data["cases"][name]
    bus = ReferenceBus(Timing(**t["timing"]))
    ctx = SIMULATED_REFERENCE_TRANSPORT.set(bus)
    seat = ENABLED.set(True)
    try:
        with installation(name, t) as field:
            _, profile = await selected_inspection(
                field,
                name,
                lambda limit: partial(
                    IndexedInspection,
                    site=t["mark"],
                    wrist_limit=limit,
                    donor_images=donor_patches(t),
                    required=t["field"],
                    gallery=templates(data["gallery"]),
                    banks=calibration(data["gallery"]),
                ),
                reference_field="zeiss-fs000",
            )
        write_json(folder / "site-profile.json", profile)
    finally:
        ENABLED.reset(seat)
        SIMULATED_REFERENCE_TRANSPORT.reset(ctx)
        if folder.exists():
            write_json(
                folder / "reference-transport.json",
                dict(enrollment=pin, **bus.report()),
            )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case", choices=["enroll", *CASES])
    n = cli.parse_args().case
    if n == "enroll":
        if FILE.exists():
            raise FileExistsError(FILE)
        write_json(FILE, dict(time=datetime.now(timezone.utc).isoformat(), **frozen()))
        FILE.with_suffix(".sha256").write_text(digest(FILE) + "\n")
    else:
        asyncio.run(run(n))
