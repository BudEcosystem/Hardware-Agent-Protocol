"""Finish the registered dim microscope work order with observed withdrawal and park."""

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from joint_mount_chd_cabinet_holdout import (
    CASE,
    DEST,
    INSTALLATION,
    LEADS,
    RegisteredMount,
    SOURCES as HOLDOUT_SOURCES,
    acceptance,
    compiled,
    match_datums,
    model_digest,
    shape_check,
    survey,
)
from joint_mount_chd_exposure_park import ParkAfterLimit

HERE = Path(__file__).resolve().parent
SOURCES = [*HOLDOUT_SOURCES, Path(__file__), HERE / "joint_mount_chd_exposure_park.py"]


class DriftingSeat(ParkAfterLimit):
    """Feed one offset encoder observation to the controller at closeout."""

    async def closeout_snapshot(self):
        sample = await super().closeout_snapshot()
        if getattr(self, "_injected_seat_drift", False):
            return sample
        self._injected_seat_drift = True
        actual = sample["joints"]
        changed = list(actual["value"])
        changed[0] += 3 * 360 / 65536
        emitted = dict(actual, value=changed)
        acceptance.save(
            self.folder / "injected-seat-readback.json",
            dict(actual=actual, emitted=emitted, counts=3, axis=1),
        )
        return dict(sample, joints=emitted)


async def run(drift, choose_rest=False):
    output = DEST / ("dim-seat-drift" if drift else "dim-settled-park")
    if choose_rest:
        output = DEST / "dim-selected-park"
    mount = RegisteredMount(
        2,
        170,
        branch_k_nm_rad=1.2,
        root_neutral_deg=15,
        paired_light=True,
        stand_height_mm=35.0,
    )
    if model_digest() != acceptance.CHECKPOINT:
        raise ValueError("Unexpected microscope checkpoint")
    output.mkdir(exist_ok=False)
    record = dict(
        state="started",
        case=CASE,
        started_at=datetime.now(timezone.utc).isoformat(),
        model_sha256=acceptance.CHECKPOINT,
        leads=[asdict(v) for v in LEADS],
        sources={p.name: acceptance.digest(p) for p in SOURCES},
        closeout="withdraw and park",
        readback_fault="three-count first sample" if drift else None,
    )
    token = INSTALLATION.set(mount)
    try:
        model = compiled(mount)
        record.update(
            matched_datum_error_mm=match_datums(model),
            preflight=survey(model),
            elastic_preflight=shape_check(model),
        )
        if (
            not record["preflight"]["accepted"]
            or not record["elastic_preflight"]["accepted"]
        ):
            record["state"] = "installation refused"
            return
        inspection = DriftingSeat if drift else ParkAfterLimit
        if choose_rest:
            import json
            from joint_mount_chd_cabinet_park_choice import screen

            ref = json.loads((DEST / "dim-field" / CASE / "result.json").read_bytes())
            plan = screen(model, ref["station_angles_deg"]["light"])
            acceptance.save(output / "rest-poses.json", plan)
            record["rest_plan_sha256"] = acceptance.digest(output / "rest-poses.json")
            for filename in (
                "joint_mount_chd_cabinet_park_choice.py",
                "joint_mount_chd_cabinet_park_loads.py",
            ):
                record["sources"][filename] = acceptance.digest(HERE / filename)

            class SelectedRest(ParkAfterLimit):
                park_azimuth_deg = plan["selected"]["azimuth_deg"]

            inspection = SelectedRest
        acceptance.save(output / "installation.json", record)
        record["capture"] = await acceptance.run_case(
            CASE, output, inspection_type=inspection
        )
        record["state"] = "acquired"
    except BaseException as exc:
        record.update(state="interrupted", error_type=type(exc).__name__)
        raise
    finally:
        INSTALLATION.reset(token)
        record.update(
            ended_at=datetime.now(timezone.utc).isoformat(), mount=asdict(mount)
        )
        acceptance.save(output / "installation.json", record)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--drift", action="store_true")
    group.add_argument("--choose-rest", action="store_true")
    a = parser.parse_args()
    asyncio.run(run(a.drift, a.choose_rest))
