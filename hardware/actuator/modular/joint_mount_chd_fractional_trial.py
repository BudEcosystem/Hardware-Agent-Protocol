"""Live microscope on a displaced detector with an independently registered optical mark."""

import argparse
import asyncio
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

import numpy as np
from bead_volume import FIELDS, Field
from joint_mount_chd_native_rate_trial import MANIFEST as PARENT
from joint_mount_chd_rate_transfer import (
    ROOT,
    DEST,
    read,
    digest,
    write_json,
    templates,
    donor_patches,
    selected_inspection,
    ReferenceBus,
    Timing,
    SIMULATED_REFERENCE_TRANSPORT,
    ENABLED,
)
from joint_mount_chd_parked_native import NativeParkedInspection, library
from joint_mount_chd_section_tracking import SectionTrackingInspection
from joint_mount_chd_subpixel_park import calibration, identify
from joint_mount_chd_edge_probe import decoded
from joint_mount_chd_reference_audit import rate_enrollment

OUT = DEST / "fractional-installation"
FILE = OUT / "enrollment.json"
# Keys give the previous enrolled work order, actual field, installed translation and gate.
CASES = {
    "offset-bright-integer": ("rate100-liu13", "liu-row-13", (0.41, -0.64), "integer"),
    "offset-bright": ("rate100-liu13", "liu-row-13", (0.41, -0.64), "phase"),
    "offset-dim": ("rate100-fs050", "zeiss-fs050", (-0.72, 0.37), "phase"),
    "offset-substitution": ("rate100-fs050", "liu-row-17", (-0.72, 0.37), "phase"),
    "offset-beyond": ("rate100-fs050", "zeiss-fs050", (2.75, -2.25), "phase"),
}


@dataclass(frozen=True)
class InstalledField(Field):
    crop_origin: tuple = ()

    @property
    def origin(self):
        return np.asarray(self.crop_origin)


@contextmanager
def installation(name, task):
    field = FIELDS[task["installed_field"]]
    alias = "installed-" + name
    if alias in FIELDS:
        raise ValueError("duplicate optical installation")
    home = (
        np.asarray(field.home, dtype=float) + [*task["installation_xy_px"], 0]
    ).tolist()
    FIELDS[alias] = InstalledField(
        **(asdict(field) | dict(home=tuple(home), crop_origin=tuple(field.origin)))
    )
    try:
        yield alias
    finally:
        del FIELDS[alias]


class PhaseInspection(SectionTrackingInspection):
    def __init__(self, *args, banks, **kwargs):
        super().__init__(*args, **kwargs)
        self.banks = banks

    def gate(self):
        base = super().gate()
        fits = []
        for fid in base["frames"]:
            frame = decoded((self.folder / "frames" / (fid + ".png")).read_bytes())
            fits.append(identify(frame, self.banks, self.required))
        shifts = np.array([f["shift"] for f in fits])
        estimate = np.median(shifts, axis=0)
        spread = float(np.max(np.linalg.norm(shifts - estimate, axis=1)))
        passed = all(f["matches"] for f in fits) and spread <= 0.08
        before = list(self.site["xy"])
        if passed:
            self.site = {**self.site, "xy": (np.asarray(before) - estimate).tolist()}
        base.update(
            coarse_released=base["released"],
            phase_shutters=fits,
            estimated_shift_px=estimate.tolist(),
            max_shift_spread_px=spread,
            original_mark_xy=before,
            applied_mark_xy=self.site["xy"],
            released=passed,
        )
        return base


def frozen():
    previous, pin = rate_enrollment()
    parent, native = rate_enrollment("native-rate")
    pri = read(previous)
    data = read(parent)
    cases = {}
    for n, (source, field, offset, gate) in CASES.items():
        t = pri["cases"][source]
        cases[n] = dict(
            t,
            fixture_field="installed-" + n,
            installed_field=field,
            installation_xy_px=list(offset),
            gate=gate,
            actual_data={
                f: digest(FIELDS[field].folder / f)
                for f in ("source.json", "volume.npz")
            },
        )
    controllers = dict(data["controllers"])
    for f in (
        "joint_mount_chd_subpixel_park.py",
        "joint_mount_chd_fractional_trial.py",
        "workcell/recorded_trial.py",
    ):
        controllers[f] = digest(Path(__file__).parent / f)
    return dict(
        parent=native,
        rate_enrollment=pin,
        cases=cases,
        controllers=controllers,
        gallery=data["gallery"],
        acceptance="Bright work order completes; dim reports a source-verified exposure limit; integer comparison, substitution and excessive displacement hold before motion. Successful parked registration error at most 0.05 px. All first attempts retained.",
    )


async def run(name):
    data = read(FILE)
    pin = digest(FILE)
    assert pin == FILE.with_suffix(".sha256").read_text().strip()
    assert {k: v for k, v in data.items() if k != "time"} == frozen()
    t = data["cases"][name]
    bus = ReferenceBus(Timing(**t["timing"]))
    folder = ROOT / name
    if folder.exists():
        raise FileExistsError(folder)
    ctx = SIMULATED_REFERENCE_TRANSPORT.set(bus)
    seated = ENABLED.set(True)
    try:
        klass, kwargs = (
            (PhaseInspection, dict(banks=calibration(data["gallery"])))
            if t["gate"] == "phase"
            else (NativeParkedInspection, dict(native_library=library(data["gallery"])))
        )
        with installation(name, t) as field:
            _, profile = await selected_inspection(
                field,
                name,
                lambda limit: partial(
                    klass,
                    site=t["mark"],
                    wrist_limit=limit,
                    donor_images=donor_patches(t),
                    required=t["field"],
                    gallery=templates(data["gallery"]),
                    **kwargs
                ),
                reference_field="zeiss-fs000",
            )
        write_json(folder / "site-profile.json", profile)
    finally:
        ENABLED.reset(seated)
        SIMULATED_REFERENCE_TRANSPORT.reset(ctx)
        if folder.exists():
            write_json(
                folder / "reference-transport.json",
                dict(enrollment=pin, **bus.report()),
            )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case", choices=["enroll", *CASES])
    name = cli.parse_args().case
    if name == "enroll":
        OUT.mkdir(exist_ok=True)
        if FILE.exists():
            raise FileExistsError(FILE)
        write_json(FILE, dict(time=datetime.now(timezone.utc).isoformat(), **frozen()))
        FILE.with_suffix(".sha256").write_text(digest(FILE) + "\n")
    else:
        asyncio.run(run(name))
