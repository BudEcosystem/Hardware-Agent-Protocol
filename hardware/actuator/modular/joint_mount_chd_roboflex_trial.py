"""Operate the recorded microscope with the HELU harness and installed candidate inserts."""

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import numpy as np

from joint_mount_chd_roboflex import CABLE_PROFILE, DEST, OD, MASS, RATING
from joint_mount_chd_terminal_tray import qualify, archived_spans
from joint_mount_chd_cabinet_guided_inspection import (
    GuidedMount,
    compiled,
    shape_check,
    survey,
    SOURCES,
)
from joint_mount_chd_cabinet_holdout import match_datums
from joint_mount_chd_root_cable import LEADS
from joint_mount_chd_clamped_microscope import (
    CASE,
    INSTALLATION,
    acceptance,
    model_digest,
)
from joint_mount_chd_middle_verify import verify_run
from joint_mount_chd_root_verify import clearances


class CatalogMount(GuidedMount):
    cable_density_kg_m = MASS
    clamp_geometry = DEST / "clamp-properties.json"
    curves_directory = DEST
    jacket_mm = OD


def sources():
    files = [
        *SOURCES,
        Path(__file__),
        Path(__file__).with_name("joint_mount_chd_roboflex.py"),
        Path(__file__).with_name("joint_mount_chd_roboflex_cad.py"),
        Path(__file__).with_name("joint_mount_chd_terminal_tray.py"),
        Path(__file__).with_name("joint_mount_chd_cabinet_guide_cad.py"),
    ]
    named = {p.name: p for p in files}
    for name in (
        "motion.json",
        "clamp-properties.json",
        "guided-curves.npz",
        "guided-elastic.json",
        "installed-clamp.step",
    ):
        named["25469-" + name] = DEST / name
    return named


def installation_screen(motion, free_fraction):
    if not 0 < free_fraction <= 1:
        raise ValueError("free twist length fraction must be in (0,1]")
    pairs = [(v["joint"], v["lane"]) for v in motion["spans"]]
    if pairs != [(1, 2), (1, 3), (1, 4), (2, 3), (2, 4), (3, 4)]:
        raise ValueError("incomplete six-span torsion data")
    rates = []
    for row in motion["spans"]:
        lo, hi = row["twist_range_deg"]
        length = row["central_free_m"] * free_fraction
        if not (np.isfinite([lo, hi, length]).all() and lo <= hi and length > 0):
            raise ValueError("invalid measured twist interval or length")
        rates.append(max(abs(lo), abs(hi)) / length)
    bends = qualify(CABLE_PROFILE, archived_spans())
    return dict(
        accepted=bends["accepted"] and max(rates) <= RATING,
        free_fraction=free_fraction,
        max_average_deg_m=max(rates),
        bend_ok=bends["accepted"],
    )


def installed_mount(mount_type=CatalogMount):
    return mount_type(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=35,
    )


def preflight(mount, fraction):
    model = compiled(mount)
    return dict(
        cable_screen=installation_screen(
            json.loads((DEST / "motion.json").read_text()), fraction
        ),
        preflight=survey(model),
        elastic_preflight=shape_check(model, DEST, OD),
        datum_error_mm=match_datums(model),
    )


async def acquire(
    folder,
    fraction,
    *,
    inspection_type=None,
    extra_sources=None,
    mount_type=CatalogMount,
):
    if inspection_type is None:
        from joint_mount_chd_field_motion_trial import (
            FieldMotionInspection,
            extra_sources as optical_sources,
        )

        inspection_type = FieldMotionInspection
        extra_sources = optical_sources() | (extra_sources or {})
    folder = folder.resolve()
    mount = installed_mount(mount_type)
    rec = dict(
        started_at=datetime.now(timezone.utc).isoformat(),
        state="started",
        case=CASE,
        leads=[asdict(v) for v in LEADS],
        model_sha256=acceptance.CHECKPOINT,
        sources={
            k: acceptance.digest(p)
            for k, p in (sources() | (extra_sources or {})).items()
        },
    )
    folder.mkdir(parents=True, exist_ok=False)
    token = INSTALLATION.set(mount)
    try:
        rec.update(preflight(mount, fraction))
        if not all(
            rec[key]["accepted"]
            for key in ("cable_screen", "preflight", "elastic_preflight")
        ):
            rec["state"] = "installation refused"
            return
        if model_digest() != acceptance.CHECKPOINT:
            raise ValueError("microscope checkpoint unavailable")
        acceptance.save(folder / "installation.json", rec)
        rec["capture"] = await acceptance.run_case(
            CASE, folder, inspection_type=inspection_type
        )
        rec["state"] = "acquired"
    except (asyncio.CancelledError, KeyboardInterrupt) as exc:
        rec.update(state="interrupted", error_type=type(exc).__name__)
        raise
    except Exception as exc:
        rec.update(state="failed", error_type=type(exc).__name__)
        raise
    finally:
        INSTALLATION.reset(token)
        rec.update(ended_at=datetime.now(timezone.utc).isoformat(), mount=asdict(mount))
        acceptance.save(folder / "installation.json", rec)


def verify(folder):
    spec = json.loads((folder / "installation.json").read_bytes())
    if spec["state"] == "installation refused":
        mount = installed_mount()
        token = INSTALLATION.set(mount)
        try:
            report = preflight(mount, spec["cable_screen"]["free_fraction"])
        finally:
            INSTALLATION.reset(token)
        if not any(
            not report[k]["accepted"]
            for k in ("cable_screen", "preflight", "elastic_preflight")
        ):
            raise ValueError("refused installation passes preflight on replay")
        if (
            any(spec[k] != v for k, v in report.items())
            or "capture" in spec
            or (folder / CASE).exists()
        ):
            raise ValueError("refusal evidence disagrees with replay")
        acceptance.save(folder / "installation-verification.json", report)
        return
    if "joint_mount_chd_field_motion.py" in spec["sources"]:
        from joint_mount_chd_field_motion_verify import verify as verify_optics

        settings = json.loads((folder / CASE / "field-motion.json").read_bytes())
        if not settings["enforced"]:
            mode = "endpoint-only"
        elif settings["injection"]:
            mode = "excursion"
        else:
            mode = "healthy"
        return verify_optics(folder, mode)
    verify_run(
        folder,
        LEADS,
        CatalogMount,
        sources(),
        clearances,
        "J1-to-J2 channel",
        rejected_check=clearances,
    )
    result = json.loads((folder / "verified.json").read_text())
    assert result["last_phase"] == "park" and result["max_loaded_socket_mm"] < 0.25


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["acquire", "verify"])
    p.add_argument("folder", type=Path)
    p.add_argument("--free-fraction", type=float, default=1.0)
    a = p.parse_args()
    if a.action == "acquire":
        asyncio.run(acquire(a.folder, a.free_fraction))
    else:
        verify(a.folder)
