"""Identify, inspect and return occupied optical witness slides without advance knowledge of their marks."""

import hashlib
import json

from triAct.loader.endpoint import SENSOR
from .gauge_experiment import call
from .gauge_measurement import match_glass
from .spot_inspection import inspect, validate_inspection


def empty_stage(inventory):
    contacts = {
        name for i, name in enumerate(SENSOR) if inventory["sensors"] & (1 << i)
    }
    return (
        not inventory["stage"]
        and not inventory["uncertain"]
        and not inventory["action"]
        and {
            "grip_empty",
            "jaw_open",
            "stage_empty",
            "x_clear",
            "braked",
            "gate_closed",
        }
        <= contacts
        and not (
            {"grip_glass", "stage_glass", "motion", "condenser_supply", "brake_free", "gate_open"}
            & contacts
        )
    )


async def inspect_cassette(client, rid, slots, **options):
    validate_inspection(**options)
    if slots is not None and (
        not slots
        or len(set(slots)) != len(slots)
        or any(type(s) is not int or not 1 <= s <= 6 for s in slots)
    ):
        raise ValueError("Choose distinct cassette slots between 1 and 6.")
    plan = json.dumps([slots, options], sort_keys=True)
    prefix = "spot-cassette-" + hashlib.sha256(plan.encode()).hexdigest()[:12] + "-"

    async def act(tool, key, why, **args):
        return await call(
            client, tool, run_id=rid, key=prefix + key, reason=why, **args
        )

    original = (
        await act(
            "read_inventory",
            "inventory",
            "Find the occupied shelves in the enrolled cassette.",
        )
    )["loader"]
    if (
        not empty_stage(original)
        or len(original["slots"]) != 6
        or original["slots"] != original["registered_slots"]
    ):
        raise ValueError(
            "Start the batch at a confirmed empty stage and gripper with the enrolled slides in their shelves."
        )
    revision = original["revision"]
    records = []
    observed = {}
    for slot in slots or range(1, 7):
        alias = original["slots"][slot - 1]
        if not alias:
            continue

        def local(name):
            return f"shelf-{slot}-{name}"

        loaded = (
            await act(
                "transfer_slide",
                local("load"),
                f"Seat the glass from shelf {slot} to read its physical mark.",
                direction="load",
                slot_number=slot,
                slide_id=alias,
                expected_tick=revision,
            )
        )["loader"]
        key = local("identity")
        label = (
            await act(
                "read_slide_identity",
                key,
                "Read the mark on the glass independently of the shelf label.",
            )
        )["slide_identity"]
        match_glass(label, loaded)
        if label["source_slot"] != slot or loaded["revision"] != revision + 1:
            raise ValueError(
                "The seated glass has a different source shelf or custody revision."
            )
        uid = label["slide_uid"]
        duplicate = uid in observed
        if duplicate:
            inspection = dict(
                status="duplicate_uid",
                marks=[],
                probe=None,
                summary=f"Repeated physical glass mark {uid} at shelf {slot}.",
            )
        else:
            inspection = await inspect(
                client, rid, identity=(prefix + key, label), **options
            )
        record = dict(slot=slot, slide_uid=uid, inspection=inspection)
        records.append(record)
        if duplicate:
            previous = observed[uid]
            previous["identity_status"] = record["identity_status"] = "duplicate_uid"
            await act(
                "remember_observation",
                local("ambiguous-uid"),
                "Retain both source readings so the repeated mark cannot uniquely identify either glass.",
                topic="inspection.dark-marks",
                note=f"Physical mark {uid} occurs on shelves {previous['slot']} and {slot}. Identify their observations by shelf and custody revision.",
                evidence_keys=[
                    prefix + f"shelf-{previous['slot']}-identity",
                    prefix + key,
                ],
            )
        else:
            observed[uid] = record
        if inspection["status"] == "inconclusive" and (
            inspection.get("probe") or inspection.get("previous_probe")
        ):
            return dict(
                status="held_for_inspection",
                shelves=records,
                stage=alias,
                revision=loaded["revision"],
                summary=f"Glass {uid} from shelf {slot} remains held after an inconclusive motion challenge.",
            )
        returned = (
            await act(
                "transfer_slide",
                local("return"),
                f"Restore the inspected glass to its source shelf {slot}.",
                direction="return",
                slot_number=slot,
                slide_id=alias,
                expected_tick=loaded["revision"],
            )
        )["loader"]
        if (
            not empty_stage(returned)
            or returned["slots"] != original["slots"]
            or returned["revision"] != revision + 2
            or any(
                returned[k] != original[k]
                for k in (
                    "cassette_id",
                    "registration_id",
                    "controller_boot",
                    "custody_epoch",
                )
            )
        ):
            raise ValueError(
                "The complete shelf inventory and return revision do not match the starting cassette."
            )
        revision = returned["revision"]
        record["returned_revision"] = revision
        if duplicate:
            return dict(
                status="duplicate_uid",
                shelves=records,
                stage="",
                revision=revision,
                summary=f"Two shelves carry the physical glass mark {uid}. Both glasses were returned; attribution is unresolved.",
            )
    totals = [m["classification"] for s in records for m in s["inspection"]["marks"]]
    summary = (
        f"Inspected and returned {len(records)} glasses. {totals.count('moves_with_glass')} glass-moving marks "
        f"and {totals.count('image_fixed')} image-fixed mark observations across their surveyed fields."
    )
    unresolved = sum(s["inspection"]["status"] == "inconclusive" for s in records)
    if unresolved:
        summary += f" {unresolved} fields were inconclusive."
    return dict(
        status="returned", shelves=records, stage="", revision=revision, summary=summary
    )
