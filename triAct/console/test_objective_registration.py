"""Real OR1 pseudo-terminal, BHMS observation and corruption/custody tests."""

import asyncio
from contextlib import AsyncExitStack
import json
import os
from pathlib import Path
import pty
import select
import tempfile
import threading
import time
import tty
import unittest
from bhms.client import Client
from . import objective_sensor as sensor
from . import objective_registration as reg

UID = "e66123456789abcd"
BOOT = "789abcde789abcde"


def burst(mark):
    base = [696] * 5
    rows = [base + [0]]
    for i, value in enumerate(mark):
        phase = base.copy()
        phase[i] = 90 if value else 691
        rows.append(phase + [46])
    return rows + [base + [0]]


class OpticalPty:
    """Only the test stand models coupling to a turret; USB carries ADC phases independently."""

    def __init__(self, observed, *, cold=False):
        self.master, self.slave = pty.openpty()
        tty.setraw(self.slave)
        self.path = os.ttyname(self.slave)
        self.observed = observed
        self.stop = threading.Event()
        self.fault = None
        self.mutate_reply = None
        self.boot = BOOT
        self.seq = 0
        self.monitor = sensor.proof.Monitor()
        # Independent initial installation deliberately unseats the stem before registration.
        if not cold:
            self.monitor.update(burst([0] * 5))
        self.worker = threading.Thread(target=self.run, daemon=True)
        self.worker.start()

    def bits(self):
        val = self.observed()
        if self.fault == "unseated" or val not in sensor.proof.IDS:
            return [0] * 5
        if self.fault == "wrong":
            val = "4x" if val != "4x" else "40x"
        return [int(v == val) for v in sensor.proof.IDS] + [1, 1]

    def scan(self):
        frame = burst(self.bits())
        if self.fault == "line":
            frame[2][5] = 2
        self.monitor.update(frame)
        return frame

    def run(self):
        buf = b""
        while not self.stop.is_set():
            self.scan()
            if not select.select([self.master], [], [], 0.002)[0]:
                continue
            buf += os.read(self.master, 256)
            if b"\n" not in buf:
                continue
            line, buf = buf.split(b"\n", 1)
            nonce = sensor.proof.challenge(line.decode())
            if not nonce:
                continue
            self.seq += 1
            start = time.monotonic()
            raw = []
            for _ in range(3):
                raw.append(self.scan())
                time.sleep(0.011)
            lens, _ = sensor.proof.stable(raw)
            if lens != self.monitor.last:
                lens = None
            row = dict(
                v="OR1",
                nonce=nonce,
                uid=UID,
                boot=self.boot,
                seq=self.seq,
                ms=int((time.monotonic() - start) * 1000),
                seat_epoch=self.monitor.epoch,
                continuity_epoch=self.monitor.continuity_epoch,
                departure=self.monitor.release,
                raw=raw,
                objective=lens,
            )
            if self.fault == "replay":
                row["seq"] = 1
            if self.fault == "open":
                row["raw"][0][0][0] = 1023
            if self.mutate_reply:
                self.mutate_reply(row)
            if self.fault != "silent":
                os.write(self.master, (json.dumps(row) + "\n").encode())

    def close(self):
        self.stop.set()
        self.worker.join(2)
        os.close(self.master)
        os.close(self.slave)


async def served(st, root, observed, *, cold=False):
    p = OpticalPty(observed, cold=cold)
    st.callback(p.close)
    r = sensor.Reader(p.path, UID)
    st.callback(r.serial.close)
    service = sensor.build_server(r, root / "objective-service")
    st.push_async_callback(service.close)
    address = "unix:" + str(root / "objective.sock")
    listener = await service.listen(address)
    st.push_async_callback(listener.close)
    return p, address


async def fixture_registration(st, root, cfg, fixture):
    pod_pulses = fixture.plants[5].fileno()
    axis = cfg["axes"]["AX05"]
    pulse_map = {
        position: setting + "x" for setting, position in axis["settings"].items()
    }

    def present():
        pulses = int.from_bytes(os.pread(pod_pulses, 8, 0), "little", signed=True)
        return pulse_map.get(pulses)

    plant, address = await served(st, root, present)
    name = "triact-ax05"
    ports = json.loads(cfg["ports"].read_text())
    pod = await st.enter_async_context(await Client.connect(ports[name], strict=True))

    async def position(setting, _):
        current = (
            await pod.properties_read(name, "commissioned_state", fresh=True)
        ).observation.value["absolute_pulses"]
        delta = axis["settings"][setting] - current
        if not delta:
            return
        lease = (await pod.leases_acquire([name], 4000)).lease.lease_id
        try:
            op = (
                await pod.actions_invoke(
                    name,
                    "move_relative",
                    {"pulses": delta},
                    operation_key=f"commission-{setting}",
                    lease_id=lease,
                    wait_ms=300,
                )
            ).operation
            while not op.settled:
                op = (await pod.operations_wait(op.operation_id, 200)).operation
            assert op.state == "completed", op
        finally:
            await pod.leases_release(lease)

    # Finish on the original 10x so the existing full console run starts at its witnessed datum.
    barrels = {n: f"Barrel-{n}-A" for n in reversed(axis["settings"])}
    result = await reg.commission(
        cfg,
        address,
        UID,
        "fixture-stand",
        "fixture-OR1",
        barrels,
        1,
        root / "optical-registration",
        position,
    )
    return plant, result


class ObjectiveReader(unittest.IsolatedAsyncioTestCase):
    def test_published_fixture_binding(self):
        archive = Path(__file__).parent / "review/objective-identity"
        record = json.loads((archive / "accepted-frame.json").read_text())
        w = record["objective_identity"]
        registration = json.loads((archive / "commissioned-barrels.json").read_text())
        self.assertEqual(reg.digest(archive / "accepted-sensor.raw"), record["sha256"])
        self.assertEqual(w["pixel_sha256"], record["sha256"])
        self.assertEqual(
            w["registration"], reg.digest(archive / "commissioned-barrels.json")
        )
        self.assertEqual(
            (w["frame_id"], w["camera_operation_id"]),
            (record["frame_id"], record["operation_id"]),
        )
        first, last = w["before"], w["after"]
        for sample in (first, last):
            setting = sensor.decode(sample)[:-1]
            self.assertEqual(sample["source"], "fixture")
            self.assertEqual(
                registration["barrels"][setting]["barrel_id"], w["barrel_id"]
            )
            self.assertEqual(sample["boot"], registration["boot"])
            self.assertEqual(sample["uid"], registration["uid"])
        self.assertEqual(first["seat_epoch"], last["seat_epoch"])
        self.assertLess(first["seq"], last["seq"])
        refused = json.loads((archive / "quarantined-exposure.json").read_text())
        self.assertNotEqual(refused["frame_id"], record["frame_id"])
        self.assertIsNone(refused["after"])
        self.assertEqual(refused["state"]["status"], "quarantined")

    async def test_challenged_raw_and_quarantine_survives_new_client(self):
        self.held = "10x"
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            p, addr = await served(st, root, lambda: self.held)
            conn = await reg.connect(st, addr, UID, "fixture")
            with self.assertRaisesRegex(ValueError, "provenance"):
                await reg.connect(st, addr, UID, "hardware-usb")
            first = await reg.sample(conn, UID, "fixture")
            cfg = {
                "record": {
                    "uid": UID,
                    "boot": BOOT,
                    "source": "fixture",
                    "registered_utc": time.time() - 10,
                    "expires_utc": time.time() + 600,
                    "axis": {"settings": {"10": 0, "40": 40}},
                    "barrels": {"10": {"barrel_id": "A"}, "40": {"barrel_id": "B"}},
                },
                "state": root / "state.json",
                "digest": "c" * 64,
            }
            state = {
                "registration": cfg["digest"],
                "status": "seated",
                "witness": reg.cursor(first),
            }
            cfg["state"].write_text(json.dumps(state))
            j = reg.ObjectiveSeat(cfg, conn)
            spindle = dict(reference_valid=True, motor_permit=False, absolute_pulses=0)
            w = await j.check(spindle)
            self.assertEqual(j.summary(w)["barrel_id"], "A")
            with self.assertRaises(BlockingIOError):
                reg.ObjectiveSeat(cfg, conn)
            # A physical release and return to the SAME token is observable despite unchanged AX05.
            self.held = None
            await asyncio.sleep(0.04)
            self.held = "10x"
            await asyncio.sleep(0.02)
            with self.assertRaisesRegex(ValueError, "Uncommanded"):
                await j.check(spindle)
            j.lock.close()
            reopened = reg.ObjectiveSeat(cfg, conn)
            with self.assertRaisesRegex(ValueError, "quarantined"):
                await reopened.check(spindle)
            reopened.lock.close()
            cfg["state"].write_text(
                json.dumps({**state, "status": "moving", "target": "40"})
            )
            interrupted = reg.ObjectiveSeat(cfg, conn)
            self.assertIn("Prior objective change", interrupted.status()["reason"])
            interrupted.lock.close()
            # Independently fire each electrical/integrity challenge. Supplied identity text cannot authorize corrupt ADC.
            p.fault = "open"
            with self.assertRaisesRegex(ValueError, "refused"):
                await reg.sample(conn, UID, "fixture")
            p.fault = None

    async def test_wrong_barrel_lost_generation_and_incomplete_landing(self):
        for fault in (
            "wrong barrel",
            "reused sequence",
            "reboot",
            "stationary landing",
            "wrong target",
        ):
            with self.subTest(fault=fault):
                current = ["10x"]
                async with AsyncExitStack() as st:
                    root = Path(st.enter_context(tempfile.TemporaryDirectory()))
                    p, address = await served(st, root, lambda: current[0])
                    conn = await reg.connect(st, address, UID, "fixture")
                    first = await reg.sample(conn, UID, "fixture")
                    state = {
                        "registration": "a" * 64,
                        "status": "seated",
                        "witness": reg.cursor(first),
                    }
                    path = root / "state.json"
                    path.write_text(json.dumps(state))
                    cfg = {
                        "digest": state["registration"],
                        "state": path,
                        "record": {
                            "uid": UID,
                            "boot": BOOT,
                            "source": "fixture",
                            "registered_utc": time.time() - 1,
                            "expires_utc": time.time() + 600,
                            "axis": {"settings": {"4": -40, "10": 0, "40": 40}},
                            "barrels": {
                                x: {"barrel_id": x + "-A"} for x in ("4", "10", "40")
                            },
                        },
                    }
                    joint = reg.ObjectiveSeat(cfg, conn)
                    st.callback(joint.lock.close)
                    spindle = dict(
                        reference_valid=True, motor_permit=False, absolute_pulses=0
                    )
                    if fault == "wrong barrel":
                        current[0] = None
                        await asyncio.sleep(0.04)
                        current[0] = "4x"
                    elif fault == "reused sequence":
                        p.fault = "replay"
                    elif fault == "reboot":
                        p.boot = "bc" * 8
                    elif fault == "stationary landing":
                        joint.begin("10")
                    else:
                        joint.begin("40")
                        current[0] = None
                        await asyncio.sleep(0.04)
                        current[0] = "4x"
                        spindle["absolute_pulses"] = 40
                    with self.assertRaisesRegex(ValueError, "quarantined"):
                        await joint.check(
                            spindle, landing=joint.state["status"] == "moving"
                        )
                    self.assertEqual(
                        json.loads(path.read_text())["status"], "quarantined"
                    )


if __name__ == "__main__":
    unittest.main()
