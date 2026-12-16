"""Side-mounted camera readback, with independent loader custody and stand-position guards."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time
import numpy as np
from bhms.client import Client
from triAct.camera.endpoint import DEVICE as CAMERA
from triAct.camera.owner import advanced
from triAct.loader.endpoint import DEVICE as LOADER
from triAct.console.installed import reading
from triAct.console.focus_home import (
    compact,
    idle,
    valid_inventory,
    custody_state,
    write,
    lock_scope,
)
from .codes import decode, require, Refused, payload

HOST_BOOT = Path("/proc/sys/kernel/random/boot_id")


class Unknown(RuntimeError):
    pass


def uidkey(a, b):
    return hashlib.sha256((a + "\0" + b).encode()).hexdigest()


def read_profile(path):
    path = Path(path).resolve()
    c = json.loads(path.read_text())
    require(c.get("schema") == "triact.slide-identity/1", "Unsupported identity station profile")
    for key in (
        "station_id",
        "scope_id",
        "mount_id",
        "qualification_id",
        "camera_id",
        "camera_serial",
        "camera_endpoint",
        "controller_boot",
        "cassette_id",
        "registration_id",
    ):
        require(isinstance(c.get(key), str) and c[key].strip(), "Missing " + key)
    require(
        re.fullmatch(r"[0-9a-f]{16}", c["controller_boot"]) and int(c["controller_boot"], 16) > 0,
        "Commissioned loader boot required",
    )
    require(type(c.get("fixture")) is bool, "Declare the evidence mode explicitly")
    if "loader_dock_sha256" in c:
        require(isinstance(c["loader_dock_sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", c["loader_dock_sha256"]),
                "Pin the commissioned stage docking receipt with 64 lowercase hexadecimal digits")
    require(
        set(c["axes"]) == {f"AX0{i}" for i in range(1, 6)}, "Qualify both focus, XY and turret axes"
    )
    for a, v in c["axes"].items():
        require(
            re.fullmatch(r"[0-9a-f]{24}", v["uid"])
            and type(v["boot"]) is int
            and v["boot"] > 0
            and type(v["pulses"]) is int,
            "Invalid axis register " + a,
        )
    require(
        len(c["shape"]) == 2 and all(type(n) is int and n >= 120 for n in c["shape"]),
        "Set the surveyed native height and width",
    )
    pts = np.asarray(c["corners_px"], dtype=float)
    require(
        pts.shape == (4, 2)
        and np.isfinite(pts).all()
        and np.all(pts >= 0)
        and np.all(pts < np.array(c["shape"][::-1])),
        "Register the four active QR corners on a physical test slide",
    )
    turns = np.roll(pts, -1, axis=0) - pts
    crosses = turns[:, 0] * np.roll(turns[:, 1], -1) - turns[:, 1] * np.roll(turns[:, 0], -1)
    require(
        (np.all(crosses > 1) or np.all(crosses < -1))
        and np.linalg.norm(turns, axis=1).min() >= 21 * 3.5,
        "Register the ordered corners of a resolved convex QR symbol",
    )
    require(
        0
        < c["position_tolerance_px"]
        <= 0.07 * np.linalg.norm(pts - np.roll(pts, 1, axis=0), axis=1).min(),
        "Corner tolerance exceeds 7% of projected symbol width",
    )
    for key in ("ports_file", "camera_output", "audit_state_dir"):
        c[key] = (path.parent / c[key]).resolve()
    return c


def compare_corners(a, b):
    a = np.array(a)
    b = np.array(b)
    return min(
        float(np.max(np.linalg.norm(a - np.roll(seq, n, axis=0), axis=1)))
        for seq in (b, b[::-1])
        for n in range(4)
    )


def read_native(c, fid, operation_id, digest):
    require(re.fullmatch("[0-9a-f]{32}", fid), "Invalid camera frame ID")
    root = Path(c["camera_output"]) / "frames" / fid
    meta = json.loads((root / "frame.json").read_text())
    require(
        meta["frame_id"] == fid
        and meta["sha256"] == digest
        and meta["operation_id"] == operation_id
        and meta["serial"] == c["camera_serial"]
        and meta["camera_id"] == c["camera_id"]
        and (meta["raw"], meta["metadata"])
        == (f"frames/{fid}/sensor.raw", f"frames/{fid}/frame.json"),
        "Camera receipt or raw provenance mismatch",
    )
    bits = meta["valid_bits"]
    storage = meta["storage_bits"]
    require(
        storage == (8 if bits == 8 else 16)
        and meta["row_padding_bytes"] == 0
        and meta["byte_order"] in ("big", "little")
        and meta["valid_bit_alignment"] == "lsb"
        and meta["fourcc"] in ("YYYY", "RGGB", "BGGR", "GRBG", "GBRG")
        and [meta["height"], meta["width"]] == c["shape"],
        "Native camera geometry changed",
    )
    data = (root / "sensor.raw").read_bytes()
    require(
        len(data) == meta["width"] * meta["height"] * (storage // 8)
        and hashlib.sha256(data).hexdigest() == digest,
        "Raw image hash or length disagrees",
    )
    pix = np.frombuffer(
        data, dtype="u1" if storage == 8 else ("<u2" if meta["byte_order"] == "little" else ">u2")
    ).reshape(c["shape"])
    return meta, pix


def profile_digest(c):
    physical = {
        k: v
        for k, v in c.items()
        if k not in ("ports_file", "camera_output", "audit_state_dir", "camera_endpoint")
    }
    return hashlib.sha256(
        json.dumps(physical, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def sensor_frame(c, op, start, end):
    require(op.state == "completed" and op.operation_id, "Camera did not complete")
    rec = op.result
    fid = rec["frame_id"]
    meta, pix = read_native(c, fid, op.operation_id, rec["sha256"])
    require(
        all(meta.get(k) == v for k, v in rec.items()), "Camera receipt or raw provenance mismatch"
    )
    bits = meta["valid_bits"]
    t = datetime.fromisoformat(meta["request_utc"])
    q = datetime.fromisoformat(meta["pull_utc"])
    require(
        t.tzinfo and q.tzinfo and start - 0.25 <= t.timestamp() <= q.timestamp() <= end + 0.25,
        "Stale frame returned for label acquisition",
    )
    ev = decode(pix, bits, [0.0, 0.0, 1.0, 1.0], registration=c["corners_px"])
    err = compare_corners(ev["corners_px"], c["corners_px"])
    require(
        err <= c["position_tolerance_px"], "Observed QR is outside the surveyed stage footprint"
    )
    stamp = (meta["sequence"], meta["device_timestamp_us"])
    barrier = (meta["barrier_sequence"], meta["barrier_device_timestamp_us"])
    require(
        stamp != (None, None) and advanced(barrier, stamp) and meta["stream_epoch"],
        "Camera exposure did not advance beyond the flush barrier",
    )
    settings = {
        k: meta[k]
        for k in (
            "width",
            "height",
            "fourcc",
            "valid_bits",
            "exposure_us",
            "gain_pct",
            "stream_epoch",
        )
    }
    return dict(
        **ev,
        frame_id=fid,
        raw=meta["raw"],
        sha256=rec["sha256"],
        operation_id=op.operation_id,
        position_error_px=err,
        stamp=stamp,
        barrier=barrier,
        settings=settings,
    )


class Station:
    def __init__(self, c):
        self.c = c
        self.devices = {}
        self.leases = {}
        self.renew = None

    def guard(self):
        if self.renew is not None and self.renew.done():
            self.renew.result()
            raise Refused("Identity reservation expired")

    @asynccontextmanager
    async def connected(self):
        c = self.c
        ports = json.loads(Path(c["ports_file"]).read_text())
        locs = {LOADER: ports[LOADER], CAMERA: c["camera_endpoint"]}
        for a in c["axes"]:
            name = "triact-" + a.lower()
            locs[name] = ports[name]
        async with AsyncExitStack() as s:
            for name, addr in locs.items():
                self.devices[name] = await s.enter_async_context(
                    await Client.connect(addr, strict=True)
                )
            cam = self.devices[CAMERA]
            desc = (await cam.devices_describe(CAMERA)).description
            require(
                desc.identity
                and desc.identity.serial_number == c["camera_serial"]
                and await reading(cam, CAMERA, "camera_id") == c["camera_id"],
                "Incorrect label camera",
            )
            for name, v in self.devices.items():
                lease = (await v.leases_acquire([name], 6000)).lease.lease_id
                self.leases[name] = lease
                s.push_async_callback(v.leases_release, lease)

            async def renew_all():
                while True:
                    await asyncio.sleep(1.2)
                    await asyncio.gather(
                        *(v.leases_renew(self.leases[n], 6000) for n, v in self.devices.items())
                    )

            self.renew = asyncio.create_task(renew_all())
            try:
                yield self
            finally:
                self.renew.cancel()
                await asyncio.gather(self.renew, return_exceptions=True)

    async def snapshot(self):
        self.guard()
        c = self.c
        sp = {}
        for a, expected in sorted(c["axes"].items()):
            name = "triact-" + a.lower()
            r = await reading(self.devices[name], name, "commissioned_state")
            idle(r)
            require(
                (r["axis"], r["uid"], r["boot"], r["absolute_pulses"], r["encoder_evidence"])
                == (
                    a,
                    expected["uid"],
                    expected["boot"],
                    expected["pulses"],
                    "simulated" if c["fixture"] else "measured",
                ),
                "Wrong stand pose or axis identity: " + a,
            )
            sp[a] = compact(r)
        inv = await reading(self.devices[LOADER], LOADER, "inventory")
        require(
            (
                inv["cassette_id"],
                inv["registration_id"],
                inv["controller_boot"],
                inv["sensor_evidence"],
            )
            == (
                c["cassette_id"],
                c["registration_id"],
                c["controller_boot"],
                "simulated" if c["fixture"] else "controller-reported sensors",
            ),
            "Unexpected loader, registration or evidence mode",
        )
        valid_inventory(inv)
        return sp, inv

    async def action(self, name, action, args, key, limit):
        self.guard()
        v = self.devices[name]
        async with asyncio.timeout(limit):
            op = (
                await v.actions_invoke(
                    name, action, args, operation_key=key, lease_id=self.leases[name], wait_ms=0
                )
            ).operation
            while not op.settled:
                self.guard()
                op = (await v.operations_wait(op.operation_id, 100)).operation
            require(op.state == "completed", f"{name}/{action} ended {op.state}: {op.error}")
            return op

    async def observe(self, challenge, expected_uid=None):
        require(
            re.fullmatch(r"[0-9a-f]{32}", challenge),
            "Use a fresh 128-bit lower-case hexadecimal challenge",
        )
        if expected_uid is not None:
            payload(expected_uid)
        folder = Path(self.c["audit_state_dir"])
        folder.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(folder / "observation-nonces.sqlite")
        try:
            with db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS consumed (station TEXT, challenge TEXT, PRIMARY KEY(station,challenge))"
                )
                try:
                    db.execute(
                        "INSERT INTO consumed VALUES (?,?)", (self.c["station_id"], challenge)
                    )
                except sqlite3.IntegrityError:
                    raise Refused("Observation challenge already consumed") from None
        finally:
            db.close()
        start = time.monotonic_ns()
        sp, inv = await self.snapshot()
        state = custody_state(inv)
        require(
            inv["stage"] and inv["stage"] in inv["registered_slots"],
            "Parked stage has no traceable registered slide",
        )
        frames = []
        for i in range(2):
            if i:
                check, carriage = await self.snapshot()
                require(
                    check == sp and custody_state(carriage) == state,
                    "Stage changed between native exposures",
                )
            t0 = time.time()
            op = await self.action(CAMERA, "capture", {}, uidkey(challenge, str(i)), 8.0)
            f = await asyncio.to_thread(sensor_frame, self.c, op, t0, time.time())
            if frames:
                old = frames[-1]
                require(
                    f["settings"] == old["settings"]
                    and f["frame_id"] != old["frame_id"]
                    and f["operation_id"] != old["operation_id"]
                    and advanced(old["stamp"], f["barrier"])
                    and f["slide_uid"] == old["slide_uid"]
                    and compare_corners(f["corners_px"], old["corners_px"]) <= 2.5,
                    "Repeated, unstable or contradictory label measurements",
                )
            frames.append(f)
        done, final = await self.snapshot()
        require(
            sp == done and custody_state(final) == state,
            "Custody or a registered spindle changed through acquisition",
        )
        uid = frames[-1]["slide_uid"]
        require(
            expected_uid is None or uid == expected_uid,
            "Physical label differs from the requested slide UID",
        )
        now = time.monotonic_ns()
        return dict(
            schema="triact.slide-observation/1",
            evidence="fixture-pixels" if self.c["fixture"] else "camera-pixels",
            slide_uid=uid,
            slot_alias=inv["stage"],
            source_slot=inv["registered_slots"].index(inv["stage"]) + 1,
            **{
                k: self.c[k]
                for k in (
                    "scope_id",
                    "mount_id",
                    "station_id",
                    "qualification_id",
                    "registration_id",
                    "cassette_id",
                    "controller_boot",
                    "camera_serial",
                    "camera_id",
                )
            },
            loader_revision=inv["revision"],
            custody_epoch=inv["custody_epoch"],
            axes=sp,
            challenge=challenge,
            host_boot_id=HOST_BOOT.read_text().strip(),
            issued_monotonic_ns=start,
            received_monotonic_ns=now,
            valid_until_monotonic_ns=now + 500_000_000,
            raw_frames=frames,
        )

    async def transfer(self, direction, slot, alias, inv, key):
        before = inv["revision"]
        args = dict(direction=direction, slot=slot, slide_id=alias, expected_revision=before)
        pin = self.c.get("loader_dock_sha256")
        if pin:
            dock = await reading(self.devices[LOADER], LOADER, "dock_registration")
            require(dock["required"] and dock["qualified"] and dock["receipt_sha256"] == pin
                    and dock["source"] == ("fixture" if self.c["fixture"] else "hardware"),
                    "The observed loader dock differs from the enrolled slide station")
            args["dock_sha256"] = pin
        try:
            op = await self.action(LOADER, "transfer_slide", args, key, 135.0)
            _, after = await self.snapshot()
            r = op.result
            if pin:
                require(r.get("dock_sha256")==pin and len(set(r.get("dock_samples", [])))==3,
                        "Loader did not certify three independent carriage observations at this dock")
            expected_slots = inv["slots"].copy()
            expected_slots[slot - 1] = "" if direction == "load" else alias
            require(
                r["operation"] == op.operation_id
                and r["controller_boot"] == self.c["controller_boot"]
                and r["rail_off"] is True
                and r["reported_landed"] is True
                and r["slide_id"] == alias
                and r["slot"] == slot
                and r["direction"] == direction
                and r["revision"] == after["revision"] == before + 1
                and after["custody_epoch"] == inv["custody_epoch"]
                and after["stage"] == (alias if direction == "load" else "")
                and after["slots"] == expected_slots,
                "Transfer readback disagrees with terminal receipt",
            )
        except BaseException as error:
            try:
                await self.devices[LOADER].stop(
                    "Identity audit transfer interrupted", device_ids=[LOADER], wait_ms=2000
                )
            except Exception:
                pass
            raise Unknown(
                "Transfer outcome requires witnessed custody reconciliation: " + str(error)
            ) from error
        return (
            dict(
                operation=op.operation_id,
                key=key,
                **{
                    k: r[k]
                    for k in (
                        "direction",
                        "slot",
                        "slide_id",
                        "revision",
                        "rail_off",
                        "reported_landed",
                    )
                },
            ),
            after,
        )


async def observe_stage(config, *, challenge, expected_uid=None):
    async with Station(config).connected() as station:
        return await station.observe(challenge, expected_uid)


async def audit(config, *, key):
    require(isinstance(key, str) and 1 <= len(key) <= 160, "Supply a bounded unique audit key")
    base = Path(config["audit_state_dir"]) / uidkey(config["scope_id"], config["station_id"])
    attempt = base / (uidkey("audit", key) + ".json")
    pending = base / "pending.json"
    result = dict(
        schema="triact.slide-map/1",
        status="starting",
        key=key,
        mapped_slots={},
        transfers=[],
        expected_aliases=[],
    )
    owned = False
    with lock_scope(base):
        require(not attempt.exists(), "Audit key already journaled. Read the previous receipt.")
        async with Station(config).connected() as st:
            _, inv = await st.snapshot()
            if pending.exists():
                previous = json.loads(pending.read_text())
                require(
                    (
                        previous["registration_id"],
                        previous["custody_epoch"],
                        previous["controller_boot"],
                    )
                    != (inv["registration_id"], inv["custody_epoch"], inv["controller_boot"]),
                    "Unresolved identity audit requires independent loader reconciliation",
                )
            require(
                not inv["stage"] and inv["slots"] == inv["registered_slots"],
                "Start with the registered cassette fully returned and stage empty",
            )
            result.update(
                status="auditing",
                evidence="fixture-pixels" if config["fixture"] else "camera-pixels",
                registration_id=inv["registration_id"],
                cassette_id=inv["cassette_id"],
                custody_epoch=inv["custody_epoch"],
                controller_boot=inv["controller_boot"],
                expected_aliases=inv["registered_slots"],
                initial_revision=inv["revision"],
            )
            write(attempt, result)
            owned = True
            try:
                for slot, alias in enumerate(result["expected_aliases"], 1):
                    if not alias:
                        continue
                    for mode in ("load", "identify", "return"):
                        k = uidkey(key, f"{slot}/{mode}")
                        write(
                            pending,
                            {
                                **{
                                    p: inv[p]
                                    for p in (
                                        "registration_id",
                                        "custody_epoch",
                                        "controller_boot",
                                        "revision",
                                    )
                                },
                                "transfer_key": k,
                                "stage": inv["stage"],
                                "slot": slot,
                                "mode": mode,
                                "audit_key": key,
                            },
                        )
                        if mode == "identify":
                            observation = await st.observe(secrets.token_hex(16))
                            require(
                                observation["slot_alias"] == alias
                                and observation["source_slot"] == slot,
                                "Witness does not refer to this parked slide",
                            )
                            require(
                                observation["slide_uid"]
                                not in [v["slide_uid"] for v in result["mapped_slots"].values()],
                                "Duplicate physical slide UID in the cassette",
                            )
                            result["mapped_slots"][str(slot)] = observation
                        else:
                            receipt, inv = await st.transfer(mode, slot, alias, inv, k)
                            result["transfers"].append(receipt)
                        write(attempt, result)
                    pending.unlink()
                result.update(status="verified", terminal_revision=inv["revision"])
                write(attempt, result)
                return result
            except BaseException as exc:
                result.update(status="quarantined", error=str(exc))
                if owned:
                    write(attempt, result)
                raise


def validate_live(receipt, challenge, requested_at_ns):
    now = time.monotonic_ns()
    require(
        receipt["schema"] == "triact.slide-observation/1"
        and receipt["challenge"] == challenge
        and receipt["host_boot_id"] == HOST_BOOT.read_text().strip()
        and requested_at_ns
        <= receipt["issued_monotonic_ns"]
        <= receipt["received_monotonic_ns"]
        <= now
        <= receipt["valid_until_monotonic_ns"]
        and receipt["valid_until_monotonic_ns"] - receipt["received_monotonic_ns"] == 500_000_000,
        "Observation does not belong to a live request on this host boot",
    )
    return receipt


def match_map(live, mapping):
    require(
        mapping["status"] == "verified"
        and all(
            mapping[k] == live[k]
            for k in (
                "cassette_id",
                "registration_id",
                "controller_boot",
                "custody_epoch",
                "evidence",
            )
        )
        and mapping["terminal_revision"] <= live["loader_revision"],
        "Cassette map no longer binds this custody epoch",
    )
    previous = mapping["mapped_slots"].get(str(live["source_slot"]))
    require(
        previous
        and all(
            previous[k] == live[k]
            for k in (
                "slide_uid",
                "slot_alias",
                "scope_id",
                "station_id",
                "qualification_id",
                "camera_serial",
                "mount_id",
            )
        ),
        "Seated slide conflicts with the audited source shelf",
    )
    return live
