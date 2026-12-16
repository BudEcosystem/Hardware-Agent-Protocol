"""Look up a dry slide by interrogating parked material, with durable custody transitions."""

from datetime import datetime, timezone
import json
from pathlib import Path
import time
from triAct.console.focus_home import custody_state, lock_scope, write
from triAct.console.micrometer import JobCancelled
from .codes import payload, require
from .collector import Station, Unknown, uidkey
from .console import observe

BIND = ("cassette_id", "registration_id", "controller_boot", "custody_epoch")
HINT_SCOPE = ("cassette_id", "scope_id", "station_id", "mount_id", "camera_serial")


def hint(base, memory, c, uid, slots):
    """History ranks a candidate. A different controller boot or registration can only supply a hint."""

    def eligible(proof):
        if not isinstance(proof, dict):
            return False
        slot = proof.get("source_slot")
        return (
            proof.get("slide_uid") == uid
            and type(slot) is int
            and 1 <= slot <= 6
            and slots[slot - 1]
            and all(proof.get(k) == c[k] for k in HINT_SCOPE)
            and proof.get("evidence") == ("fixture-pixels" if c["fixture"] else "camera-pixels")
        )

    options = []
    for entry in memory.find("slide.identity"):
        for e in entry.get("evidence", []):
            if eligible(e):
                options.append((entry["recorded_at"], e, "agent observation"))
    historical = []
    for path in sorted(base.glob("*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)[:64]:
        if path.name == "pending.json":
            continue
        try:
            r = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(r, dict):
            continue
        if r.get("schema") == "triact.slide-map/1" and r.get("status") == "verified":
            rows = list(r.get("mapped_slots", {}).values())
        elif r.get("schema") == "triact.slide-selection/1" and r.get("status") in (
            "loaded",
            "not_found",
        ):
            rows = r.get("observations", [])
        else:
            continue
        for e in rows:
            if eligible(e):
                when = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(
                    timespec="seconds"
                )
                historical.append((when, e, "previous verified cassette scan"))
                break
        if historical:
            break
    if not options and not historical:
        return None
    _, proof, source = max(options + historical, key=lambda x: x[0])
    return dict(
        slot=proof["source_slot"],
        source=source,
        previous_registration=proof.get("registration_id"),
        previous_revision=proof.get("loader_revision"),
    )


class SelectionStation(Station):
    def __init__(self, c, cancel):
        super().__init__(c)
        self.cancel = cancel

    def guard(self):
        if self.cancel():
            raise JobCancelled("Slide search stopped; inspect the current custody before moving.")
        return super().guard()


async def find_and_load(job, notes, key, uid):
    payload(uid)
    d = job.device
    c = d.conf["slide_identity"]["station"]
    if d.conf.get("stage_metrology"):
        pin = d.conf.get("loader_dock_sha256")
        require(pin and c.get("loader_dock_sha256",pin)==pin,
                "The metrology-equipped slide station needs the same pinned XY docking registration")
        c = {**c, "loader_dock_sha256": pin}
    directory = Path(job.dir)
    base = Path(c["audit_state_dir"]) / uidkey(c["scope_id"], c["station_id"])
    intent = uidkey(directory.name, key)
    record_path = base / ("find-" + intent + ".json")
    pending = base / "pending.json"
    result = dict(
        schema="triact.slide-selection/1",
        status="starting",
        run_id=directory.name,
        command_key=key,
        requested_uid=uid,
        transfers=[],
        observations=[],
    )

    def reserved():
        return SelectionStation(c, job.cancel).connected()

    with lock_scope(base):
        require(
            not record_path.exists(),
            "This search was already journaled. Retrieve the original run and command receipt.",
        )
        async with reserved() as st:
            park, initial = await st.snapshot()
        if pending.exists():
            outstanding = json.loads(pending.read_text())
            require(
                outstanding["registration_id"] != initial["registration_id"]
                or (
                    outstanding["controller_boot"] == initial["controller_boot"]
                    and outstanding["custody_epoch"] != initial["custody_epoch"]
                ),
                "Unresolved audit or slide search requires independent custody reconciliation",
            )
        aliases = initial["registered_slots"]
        require(
            len(aliases) == 6 and not initial["stage"] and aliases == initial["slots"],
            "Start with the enrolled cassette fully returned and the stage empty",
        )
        previous = hint(base, notes, c, uid, aliases)
        order = [i for i, alias in enumerate(aliases, 1) if alias]
        if previous:
            order.remove(previous["slot"])
            order.insert(0, previous["slot"])
        result.update(
            status="searching",
            candidate_order=order,
            registered_slots=aliases,
            historical_hint=previous,
            initial_revision=initial["revision"],
            **{k: initial[k] for k in BIND},
        )
        write(record_path, result)
        job.event(
            "decision",
            (
                f"Try shelf {previous['slot']:02d} from a previous reading, then inspect the other enrolled shelves."
                if previous
                else "Inspect occupied shelves in their registered order."
            ),
            requested_uid=uid,
            candidate_order=order,
            historical_hint=previous,
        )
        expected = initial

        def check(sp, inv):
            require(
                sp == park
                and inv["registered_slots"] == aliases
                and custody_state(inv) == custody_state(expected),
                "Custody, indexed shelf or commissioned park pose changed during the slide search",
            )

        def mark(mode, slot):
            subkey = uidkey(intent, f"{slot}/{mode}")
            write(
                pending,
                {
                    **{k: expected[k] for k in BIND},
                    "revision": expected["revision"],
                    "slot": slot,
                    "stage": expected["stage"],
                    "mode": mode,
                    "transfer_key": subkey,
                    "selection_key": intent,
                },
            )
            return subkey

        async def transfer(mode, slot):
            nonlocal expected
            async with reserved() as station:
                sp, inv = await station.snapshot()
                check(sp, inv)
                subkey = mark(mode, slot)
                movement, after = await station.transfer(mode, slot, aliases[slot - 1], inv, subkey)
                expected = after
                verify, landed = await station.snapshot()
                check(verify, landed)
                require(
                    custody_state(landed)["selected_slot"] == slot,
                    "Transfer landed at an unexpected physical shelf index",
                )
                result["transfers"].append(movement)
                write(record_path, result)
                job.event(
                    "move",
                    f"{'Loaded glass from' if mode=='load' else 'Returned glass to'} shelf {slot:02d}.",
                    operation=dict(
                        id=movement["operation"],
                        device="triact-loader",
                        action="transfer_slide",
                        result=movement,
                    ),
                    phase=mode,
                    loader=landed,
                    slide_id=aliases[slot - 1],
                    slot_number=slot,
                )

        def finish(status, inv):
            result.update(
                status=status,
                terminal_revision=inv["revision"],
                terminal_stage_alias=inv["stage"],
                terminal_custody=custody_state(inv),
                terminal_sensor_bits=inv["sensors"],
                sensor_evidence=inv["sensor_evidence"],
                terminal_checked_monotonic_ns=time.monotonic_ns(),
            )
            write(record_path, result)
            if pending.exists():
                pending.unlink()

        seen = set()
        try:
            for slot in order:
                await transfer("load", slot)
                mark("identify", slot)
                witness = await observe(d, directory)
                require(
                    witness["source_slot"] == slot
                    and witness["slot_alias"] == aliases[slot - 1]
                    and witness["axes"] == park
                    and witness["loader_revision"] == expected["revision"]
                    and all(witness[k] == expected[k] for k in BIND),
                    "Optical observation does not bind the candidate load",
                )
                observed = witness["slide_uid"]
                result["observations"].append(witness)
                write(record_path, result)
                async with reserved() as st:
                    sp, inv = await st.snapshot()
                    check(sp, inv)
                    require(
                        observed not in seen,
                        "Two inspected shelves have the same printed UID; inspect the seated glass",
                    )
                    seen.add(observed)
                    job.event(
                        "status",
                        f"Shelf {slot:02d} read as {observed} on two exposures.",
                        slide_identity=witness,
                        loader=inv,
                        slot_number=slot,
                    )
                    if observed == uid:
                        result["matched_slot"] = slot
                        finish("loaded", inv)
                        return result
                await transfer("return", slot)
            async with reserved() as st:
                sp, inv = await st.snapshot()
                check(sp, inv)
                require(
                    not inv["stage"] and inv["slots"] == aliases,
                    "Final cassette is not fully returned",
                )
                finish("not_found", inv)
            return result
        except BaseException as exc:
            result.update(
                status="quarantined", reason=str(exc), last_verified_revision=expected["revision"]
            )
            write(record_path, result)
            job.event(
                "status",
                "Slide search stopped. Check the seated glass and custody before any further transfer.",
                selection_fault=dict(
                    reason=str(exc),
                    last_verified_revision=expected["revision"],
                    transfers=len(result["transfers"]),
                    inspected=len(result["observations"]),
                ),
            )
            if isinstance(exc, (Unknown, JobCancelled)):
                raise
            raise ValueError("Slide search stopped: " + str(exc)) from exc
