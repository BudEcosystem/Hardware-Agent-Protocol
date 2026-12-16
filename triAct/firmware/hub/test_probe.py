"""Native stage-port recovery frames. Optionally archive the exact exercised branch."""

import argparse
import hashlib
import json
from pathlib import Path
import time
import unittest
from ..link import MANUAL_FAULT, Mode, Op, Reply, Request, Status, probe_reference_code
from .fixture import native_fixture
from .load_fixture import DriveLoad, plant_snapshot
from .transport import Command, Outcome, HubError

REPORT = {}
LOAD = DriveLoad(
    "Synthetic constant load, 13 upstream and 6 downstream pulses",
    4,
    1,
    1,
    1,
    1,
    1,
    20,
    0,
    0,
    19,
    ((0, 1, 1),),
    upstream_backlash_pulses=13,
)


class NativeProbe(unittest.TestCase):
    def test_subframe_port_fence_and_both_drive_directions(self):
        with native_fixture(clutch_axes=(3, 4), drive_loads={3: LOAD, 4: LOAD}) as f:
            h = f.connection
            info = h.info()
            self.assertEqual((info.active, info.stage_recovery_revision), (0, 1))
            caps = {}
            for port in (1, 3, 4):
                st, data = h.command(Command.FORWARD, port, Request(Op.READ, a=84).encode())
                r = Reply.decode(data)
                self.assertEqual((st.active, r.permit, r.vm_mv), (0, False, 0))
                cap = (r.stage_recovery_revision, r.probe_engage_ms)
                self.assertEqual(cap, (None, None) if port == 1 else (1, 200))
                caps[port] = dict(uid=r.uid, revision=cap[0], engage_ms=cap[1], vm_mv=r.vm_mv)
            REPORT["passive_preflight"] = dict(hub_revision=info.stage_recovery_revision, pods=caps)
            for port in (1, 2, 5, 6, 7, 8, 9):
                for op in (Op.PROBE_REFERENCE, Op.RECOVER_MANUAL):
                    with self.assertRaises(HubError) as e:
                        h.command(
                            Command.FORWARD,
                            port,
                            Request(op, 1, 0, 1, 4, 4, 1).encode(),
                        )
                    self.assertEqual(e.exception.status, Outcome.INVALID)
            REPORT["restricted_ports"] = [1, 2, 5, 6, 7, 8, 9]
            rows = []
            for number, pulses in ((3, 8), (4, -8)):

                def tx(req):
                    _, data = h.command(Command.FORWARD, number, req.encode())
                    return Reply.decode(data)

                def poll(predicate):
                    deadline = time.monotonic() + 0.7
                    while time.monotonic() < deadline:
                        x = tx(Request(Op.READ, a=80))
                        if predicate(x):
                            return x
                        time.sleep(0.004)
                    self.fail(f"Native state did not settle: {x}")

                off_probe = tx(Request(Op.READ, a=83))
                self.assertIsNone(off_probe.probe_spindle_lower)
                clutch = tx(Request(Op.READ, a=82))
                self.assertEqual(clutch.clutch_state, "engaged")
                h.command(Command.TAKE, number)
                first = poll(lambda r: r.vm_mv >= 9300)
                claim = tx(
                    Request(
                        Op.CLAIM,
                        first.boot,
                        first.owner,
                        12,
                        900,
                        -(clutch.clutch_epoch + 1),
                        first.encoder,
                    )
                )
                self.assertEqual(claim.status, Status.OK)

                def action(op, seq, a=0, b=0, c=0):
                    return tx(Request(op, claim.boot, claim.owner, seq, a, b, c))

                p = action(
                    Op.PROBE_REFERENCE, 1, pulses, 4, probe_reference_code(0, 13, 1)
                )
                self.assertIs(p.phase_known, False)
                self.assertEqual(
                    (p.status, p.mode, p.permit), (Status.OK, Mode.WAKING, True)
                )
                hold = poll(lambda r: r.mode in (Mode.HOLD, Mode.TRIPPED))
                self.assertEqual(
                    (hold.mode, hold.phase_known, hold.remaining), (Mode.HOLD, False, 0)
                )
                interval = tx(Request(Op.READ, a=83))
                self.assertIs(interval.phase_known, False)
                self.assertEqual(
                    (interval.probe_spindle_lower, interval.probe_spindle_upper),
                    (min(0, pulses), max(0, pulses)),
                )
                no_flank = tx(Request(Op.READ, a=81))
                self.assertEqual(
                    (
                        no_flank.play_flank,
                        no_flank.modeled_spindle,
                        no_flank.phase_known,
                    ),
                    (None, None, False),
                )
                self.assertEqual(action(Op.MOVE, 2, 1, 4).status, Status.NO_REFERENCE)
                self.assertEqual(
                    action(Op.PROBE_REFERENCE, 2, -pulses, 4, 1).status, Status.BUSY
                )
                prior = plant_snapshot(f.plants[number])
                self.assertEqual(prior["rotor_pulses"], pulses)
                self.assertTrue(
                    interval.probe_spindle_lower
                    <= prior["spindle_pulses"]
                    <= interval.probe_spindle_upper
                )
                if number == 3:
                    rel = action(Op.RELEASE, 2)
                    self.assertEqual(
                        (rel.mode, rel.permit, rel.phase_known),
                        (Mode.IDLE, False, False),
                    )
                else:
                    f.set_clutch(number, "released")
                    poll(
                        lambda r: r.mode == Mode.TRIPPED
                        and r.fault == MANUAL_FAULT
                        and not r.permit
                    )
                    f.set_clutch(number, "engaged")
                    for _ in range(50):
                        contact = tx(Request(Op.READ, a=82))
                        if contact.clutch_state == "engaged":
                            break
                        time.sleep(0.003)
                    self.assertEqual(contact.clutch_state, "engaged")
                    self.assertEqual(
                        action(Op.RECOVER_MANUAL, 2, 0, -1, contact.encoder).status,
                        Status.TRIP,
                    )
                    cleared = action(
                        Op.RECOVER_MANUAL,
                        2,
                        contact.invalid_edges,
                        -1 - contact.clutch_epoch,
                        contact.encoder,
                    )
                    self.assertIs(cleared.phase_known, False)
                    self.assertEqual(
                        (cleared.status, cleared.mode, cleared.permit),
                        (Status.OK, Mode.IDLE, False),
                    )
                h.command(Command.DROP, number)
                off = poll(lambda r: r.vm_mv == 0)
                self.assertFalse(off.permit or off.phase_known)
                rows.append(
                    dict(
                        axis=number,
                        pulses=pulses,
                        spindle_interval=[
                            interval.probe_spindle_lower,
                            interval.probe_spindle_upper,
                        ],
                        independent_plant=prior,
                        terminal_encoder=hold.encoder,
                        off_volts_mv=off.vm_mv,
                        retained_phase=off.phase_known,
                    )
                )
            REPORT["actual_rack"] = rows


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--receipt", type=Path)
    arg = p.parse_args()
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(NativeProbe)
    )
    if not result.wasSuccessful():
        raise SystemExit(1)
    if arg.receipt:
        root = Path(__file__).resolve().parents[1]
        files = [
            "build/hub-emulator",
            "build/pod-emulator",
            "pod.c",
            "pod.h",
            "wire.c",
            "link.py",
            "test_pod.c",
            "hub/hub.c",
            "hub/test_probe.py",
        ]
        REPORT["sha256"] = {
            n: hashlib.sha256((root / n).read_bytes()).hexdigest() for n in files
        }
        REPORT["evidence"] = (
            "Native C hub, guarded pods and synthetic backlash/torque plant over PTY. No physical motion."
        )
        arg.receipt.write_text(json.dumps(REPORT, indent=2) + "\n")
