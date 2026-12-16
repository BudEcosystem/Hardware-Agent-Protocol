import os
from binascii import crc_hqx
import struct
import threading
from pathlib import Path
import pty
import select
import subprocess
import sys
import tempfile
import time
import tty
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from triAct.loader.client import DirectLoader, Op, encode, decode  # noqa: E402
from triAct.firmware.link import PodLink, Op as PodOp, Request  # noqa: E402


def bit(i):
    return 1 << i


class Rig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.word = d / "sensors"
        self.rail = d / "rail"
        self.aux_pin = d / "aux-permit"
        self.aux_pin.write_bytes(b"0")
        self.aux_pin_fd = os.open(self.aux_pin, os.O_RDONLY)
        self.addCleanup(os.close, self.aux_pin_fd)
        self.act = d / "outputs"
        m, s = pty.openpty()
        a, b = pty.openpty()
        self.up, self.down = m, a
        for fd in (m, s, a, b):
            self.addCleanup(os.close, fd)
        tty.setraw(s)
        tty.setraw(b)
        self.rail.write_text("1")
        self.sensors = sum(
            map(bit, [0, 1, 2, 3, 6, 8, 12, 16, 18, 20, 21, 22, 24, 26, 28])
        )
        self.publish()
        self.pod = subprocess.Popen(
            [HERE.parent / "firmware/build/pod-emulator"], stdin=a, stdout=a
        )
        self.proc = subprocess.Popen(
            [
                HERE / "build/loader-emulator",
                "--upstream",
                "-",
                "--aux",
                os.ttyname(b),
                "--sensors",
                self.word,
                "--motion-sense",
                self.rail,
                "--actuators",
                self.act,
                "--aux-permit",
                self.aux_pin,
            ],
            stdin=m,
            stdout=m,
        )

        def cleanup():
            for p in (self.proc, self.pod):
                p.terminate()
                p.wait(timeout=2)

        self.addCleanup(cleanup)
        self.uart = os.ttyname(s)
        self.client = DirectLoader(self.uart, timeout=0.15)
        self.addCleanup(self.client.close)
        self.state = self.client.command(Op.READ)

    def publish(self):
        scratch = self.word.with_suffix(".next")
        scratch.write_text(hex(self.sensors))
        scratch.replace(self.word)

    def edges(self, off=(), on=()):
        for i in off:
            self.sensors &= ~bit(i)
        for i in on:
            self.sensors |= bit(i)
        self.publish()

    def owner_command(self, op, arg=0, seq=None):
        self.state = self.client.command(
            op,
            boot=self.state.boot,
            owner=0x1ABC,
            sequence=self.state.sequence + 1 if seq is None else seq,
            argument=arg,
        )
        return self.state

    def claim(self):
        self.edges(off=[25])
        time.sleep(0.012)
        self.edges(on=[25])
        self.assertEqual(self.owner_command(Op.CLAIM, 2000, 1).status, 0)

    def expect(self, a, timeout=0.3):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            self.state = self.client.command(Op.READ)
            if self.state.action == a:
                return self.state
            self.assertFalse(self.state.fault, self.state)
            time.sleep(0.002)
        self.fail(f"Expected action {a}, got {self.state}")

    def expect_index(self, phase, pins, timeout=0.35):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.state = self.client.command(Op.READ)
            if (self.state.index_phase, self.state.index_outputs) == (phase, pins):
                return self.state
            time.sleep(0.001)
        self.fail(f"Missing phase {phase}, pins {pins}: {self.state}")

    def move_index_fixture(self, slot):
        idx = slot - 1
        if (self.sensors >> 9) & 7 == idx:
            return
        self.expect_index(2, 3)
        self.edges(off=[21], on=[29])
        self.expect_index(3, 7)
        self.edges(off=[8, 9, 10, 11])
        self.edges(on=[8] + [9 + i for i in range(3) if idx & (1 << i)])
        self.expect_index(4, 1)
        self.edges(off=[29], on=[21])

    def drive_fixture(self, actions, loading):
        for a in actions:
            self.expect(a)
            if a == 1:  # X withdrew. Origin sensing must clear after pick-up.
                self.edges(off=[4, 5], on=[3])
                if self.sensors & bit(14):
                    self.edges(off=[16 if loading else 15], on=[27 if loading else 26])
            elif a in (2, 3):
                self.edges(off=[6, 7], on=[6 if a == 2 else 7])
            elif a == 4:
                self.move_index_fixture(self.state.slot)
            elif a == 5:
                self.edges(off=[3, 5], on=[4])
                if loading:
                    self.edges(off=[26], on=[15])
            elif a == 6:
                self.edges(off=[3, 4], on=[5])
                if not loading:
                    self.edges(off=[27], on=[16])
            elif a == 7:
                self.edges(off=[13, 14, 23], on=[12, 28])
            elif a == 8:
                self.edges(off=[12, 28], on=[13, 14, 23])
            elif a in (9, 10):
                self.edges(off=[17, 18], on=[17 if a == 9 else 18])
            elif a in (11, 12):
                self.edges(off=[19, 20], on=[19 if a == 11 else 20])
        self.expect(0)
        self.assertTrue(self.state.landed)
        self.assertEqual(self.state.mode, 0)

    def begin_index(self):
        self.claim()
        self.assertEqual(self.owner_command(Op.LOAD_STAGE, 6).status, 0)
        self.expect(3)
        self.edges(off=[6], on=[7])
        return self.expect_index(2, 3)

    def reach_index(self):
        self.begin_index()
        self.edges(off=[21], on=[29])
        self.expect_index(3, 7)
        self.edges(off=[8, 9, 10, 11])
        self.edges(on=[8, 9, 11])  # requested sixth flag, still free
        return self.expect_index(4, 1)

    def test_index_target_no_pulses_while_applying_then_exclusive_stable_lock(self):
        state = self.reach_index()
        self.assertEqual(state.phase, 1)
        self.assertTrue(state.sensors & bit(29))
        self.edges(off=[29])
        time.sleep(0.007)
        self.assertEqual(self.client.command(Op.READ).index_outputs, 1)
        self.edges(on=[21])
        time.sleep(0.007)
        self.edges(off=[21])  # bounce resets dwell
        time.sleep(0.008)
        self.assertEqual(self.client.command(Op.READ).index_phase, 4)
        self.edges(on=[21])
        self.expect(11)
        self.assertEqual(self.state.index_outputs, 0)
        self.assertEqual(self.state.fault, 0)

    def test_brake_contradiction_at_target_revokes_owner_and_stop_overrides_hold(self):
        self.reach_index()
        self.edges(on=[21])  # free remains high
        fault = self.expect_index(6, 1)
        self.assertEqual((fault.owner, fault.fault), (0, 4))
        self.assertFalse(fault.claim_ready)
        self.assertEqual(self.client.command(Op.STOP).index_outputs, 0)
        self.edges(off=[29])
        time.sleep(0.03)
        state = self.client.command(Op.READ)
        self.assertFalse(state.claim_ready)
        self.assertEqual(state.owner, 0)

    def test_lost_free_mid_step_gate_and_independent_rail_cut(self):
        self.begin_index()
        self.edges(off=[21], on=[29])
        self.expect_index(3, 7)
        self.edges(off=[29])
        self.assertEqual(self.expect_index(6, 1).fault, 4)
        self.rail.write_text("0")
        self.expect_index(0, 0)
        self.rail.write_text("1")
        self.edges(on=[21])
        time.sleep(0.024)
        self.assertFalse(self.client.command(Op.READ).claim_ready)

    def test_release_timeout_and_same_target_shortcut(self):
        self.begin_index()
        failed = self.expect_index(6, 1)
        self.assertEqual(failed.fault, 5)
        self.expect_index(0, 0)  # brake stayed locked, independently qualifies
        self.claim()
        self.assertEqual(self.owner_command(Op.LOAD_STAGE, 1).status, 0)
        self.expect_index(4, 1)
        self.expect(11)
        self.assertEqual(self.state.index_outputs, 0)

    def test_missing_apply_proof_retains_only_original_lease(self):
        self.reach_index()
        self.edges(off=[29])
        self.assertEqual(self.expect_index(6, 1).fault, 5)
        self.assertNotEqual(self.owner_command(Op.RENEW, 2000).status, 0)
        self.expect_index(0, 0, timeout=2.2)
        self.assertFalse(self.state.reconciled)

    def test_target_flag_lost_while_brake_reseats(self):
        self.reach_index()
        self.edges(off=[8])
        self.assertEqual(self.expect_index(6, 1).fault, 4)
        self.edges(off=[29], on=[21])
        self.expect_index(0, 0)
        self.assertFalse(self.state.landed)

    def test_actual_target_gpio_order_and_timer_hard_gate(self):
        subprocess.run(
            [HERE / "build/index-gpio-test"], check=True, capture_output=True
        )

    def test_sensed_load_and_return(self):
        self.claim()
        self.assertEqual(self.owner_command(Op.LOAD_STAGE, 6).status, 0)
        self.drive_fixture([3, 4, 11, 6, 8, 1, 12, 2, 9, 5, 10, 7, 1], True)
        self.assertEqual(self.owner_command(Op.RENEW, 2000).status, 0)
        self.assertEqual(self.owner_command(Op.RETURN_SLOT, 6).status, 0)
        self.drive_fixture([3, 4, 2, 5, 8, 9, 1, 10, 3, 11, 6, 7, 1, 12], False)
        self.assertEqual(self.owner_command(Op.RELEASE).status, 0)

    def test_sensor_disagreement_power_loss_and_recovery(self):
        self.claim()
        self.assertEqual(self.owner_command(Op.LOAD_STAGE, 3).status, 0)
        self.expect(3)
        time.sleep(0.04)
        self.assertEqual(
            self.client.command(Op.READ).phase, 0
        )  # Y never reported the slot lane.
        self.rail.write_text("0")
        self.expect(0)
        self.assertEqual(self.state.owner, 0)
        self.assertFalse(self.state.landed)
        self.assertEqual(self.state.fault, 2)
        self.rail.write_text("1")
        self.assertEqual(
            self.owner_command(Op.CLAIM, 2000, 1).status, 3
        )  # key still held
        self.claim()
        self.edges(on=[4])  # X simultaneously at stage and clear
        self.expect(0)
        self.assertEqual(self.state.fault, 4)

    def test_refuse_unwitnessed_stage_and_replay(self):
        self.claim()
        self.edges(off=[26])  # neither explicit empty nor full
        self.assertEqual(self.owner_command(Op.LOAD_STAGE, 2).status, 3)
        self.edges(on=[26])
        self.assertEqual(self.owner_command(Op.LOAD_STAGE, 2).status, 0)
        self.assertEqual(
            self.owner_command(Op.LOAD_STAGE, 2, seq=self.state.sequence).status, 6
        )
        self.assertEqual(self.client.command(Op.STOP).owner, 0)

    def test_one_setup_key_clean_release_and_latched_idle_custody(self):
        self.claim()
        self.assertEqual(self.owner_command(Op.LOAD_STAGE, 6).status, 0)
        self.drive_fixture([3, 4, 11, 6, 8, 1, 12, 2, 9, 5, 10, 7, 1], True)
        self.assertTrue(self.owner_command(Op.RELEASE).claim_ready)
        self.rail.write_text("0")
        self.edges(off=[24])
        time.sleep(0.012)
        parked = self.client.command(Op.READ)
        self.assertTrue(parked.claim_ready)
        self.assertFalse(parked.sensors & bit(0))
        self.assertTrue(parked.sensors & bit(1))
        self.rail.write_text("1")
        self.edges(on=[24])
        self.state = self.client.command(
            Op.CLAIM, boot=parked.boot, owner=0xCA55, sequence=1, argument=1800
        )
        self.assertEqual(self.state.status, 0)
        self.state = self.client.command(
            Op.RETURN_SLOT, boot=parked.boot, owner=0xCA55, sequence=2, argument=6
        )
        self.drive_fixture([3, 4, 2, 5, 8, 9, 1, 10, 3, 11, 6, 7, 1, 12], False)
        self.state = self.client.command(
            Op.RELEASE, boot=parked.boot, owner=0xCA55, sequence=3
        )
        self.assertTrue(self.state.claim_ready)
        self.rail.write_text("0")
        self.edges(off=[2])
        time.sleep(0.015)
        self.edges(on=[2])
        self.rail.write_text("1")
        restored = self.client.command(Op.READ)
        self.assertFalse(restored.claim_ready)
        self.assertGreater(restored.custody_epoch, parked.custody_epoch)
        self.assertEqual(self.owner_command(Op.CLAIM, 1800, 1).status, 3)
        self.claim()
        self.assertEqual(self.client.command(Op.STOP).fault, 1)
        self.assertEqual(self.owner_command(Op.CLAIM, 1800, 1).status, 3)

    def test_restart_while_key_is_held_does_not_reauthorize(self):
        self.claim()
        old = self.state.boot
        args = self.proc.args
        self.proc.terminate()
        self.proc.wait(timeout=2)
        self.proc = subprocess.Popen(args, stdin=self.up, stdout=self.up)
        self.state = self.client.command(Op.READ)
        self.assertNotEqual(self.state.boot, old)
        self.assertFalse(self.state.claim_ready)
        self.assertEqual(self.owner_command(Op.CLAIM, 1800, 1).status, 3)
        self.claim()
        self.assertTrue(self.state.reconciled)

    def test_aux_transparency_power_and_stop(self):
        self.cycle_aux()
        self.assertTrue(self.enable_aux().aux_permit)
        self.client.close()
        pod = PodLink(self.uart, timeout=0.14)
        self.addCleanup(pod.close)
        first = pod.read()
        self.assertEqual(first.uid, "0123456789abcdef13579bdf")
        self.assertEqual(
            pod.exchange(Request(PodOp.CLAIM, first.boot, first.owner, 99, 500)).status,
            0,
        )
        self.rail.write_text("0")
        with self.assertRaises(TimeoutError):
            pod.exchange(Request(PodOp.RENEW, first.boot, 99, 2, 500))
        self.assertEqual(pod.stop().status, 0)
        self.assertFalse(pod.read().permit)

    def cycle_aux(self):
        self.rail.write_text("0")
        self.assertFalse(self.client.command(Op.READ).sensors & 1)
        self.rail.write_text("1")
        self.state = self.client.command(Op.READ)
        self.assertTrue(self.state.sensors & 1)
        self.assertGreater(self.state.aux_epoch, 0)
        self.assertEqual(os.pread(self.aux_pin_fd, 1, 0), b"0")
        return self.state.aux_epoch

    def enable_aux(self, epoch=None, ttl=300):
        return self.client.command(
            Op.AUX_ENABLE,
            boot=self.state.boot,
            owner=55,
            sequence=self.state.aux_epoch if epoch is None else epoch,
            argument=ttl,
        )

    def pod_request(self, request):
        # The real hub multiplexes TL and TP frames on one locked serial port.
        return PodLink.exchange(self.client.serial, request)

    def test_separate_power_conflict_fences_aux_until_measured_low(self):
        # The native serial fixture injects the two independent voltage supervisors.
        self.rail.write_text("0")
        self.edges(on=[30], off=[31])
        initial = self.client.command(Op.READ)
        self.assertTrue(initial.split_supply and initial.motor_supplies_off)
        self.edges(on=[31])
        self.state = self.client.command(Op.READ)
        self.assertTrue(self.state.condenser_power_ready)
        self.assertFalse(self.state.glass_power_ready)
        epoch = self.state.aux_epoch
        self.assertTrue(self.enable_aux(epoch).aux_permit)
        self.assertNotEqual(self.owner_command(Op.CLAIM, 1000, 1).status, 0)
        self.rail.write_text("1")
        overlap = self.client.command(Op.READ)
        self.assertTrue(overlap.glass_supply_ok and overlap.condenser_supply_ok)
        self.assertFalse(overlap.aux_permit or overlap.condenser_power_ready or overlap.glass_power_ready)
        self.assertEqual(os.pread(self.aux_pin_fd, 1, 0), b"0")
        self.rail.write_text("0")
        self.assertNotEqual(self.enable_aux(epoch).status, 0)
        self.edges(off=[31])
        self.assertTrue(self.client.command(Op.READ).motor_supplies_off)
        self.edges(on=[31])
        self.state = self.client.command(Op.READ)
        self.assertNotEqual(self.state.aux_epoch, epoch)
        self.assertTrue(self.enable_aux(self.state.aux_epoch).aux_permit)
        self.edges(off=[1])
        self.assertFalse(self.client.command(Op.READ).aux_permit)
        self.edges(on=[1])
        self.assertNotEqual(self.enable_aux(self.state.aux_epoch).status, 0)

    def test_separate_glass_supply_never_grants_auxiliary(self):
        self.rail.write_text("0")
        self.edges(on=[30], off=[31])
        self.assertTrue(self.client.command(Op.READ).motor_supplies_off)
        self.rail.write_text("1")
        self.state = self.client.command(Op.READ)
        self.assertTrue(self.state.glass_power_ready)
        self.assertFalse(self.state.condenser_power_ready)
        self.claim()
        self.assertNotEqual(self.enable_aux().status, 0)
        self.edges(on=[31])
        self.state = self.client.command(Op.READ)
        self.assertFalse(self.state.owner or self.state.aux_permit)
        self.assertNotEqual(self.state.fault, 0)
        self.assertNotEqual(self.owner_command(Op.CLAIM, 1000, 1).status, 0)

    def test_aux_epoch_excludes_local_owners_both_grant_orders(self):
        self.assertFalse(self.state.aux_permit)  # launched with input already high
        self.assertNotEqual(self.enable_aux().status, 0)
        old = self.cycle_aux()
        self.pod_request(Request(PodOp.READ))
        self.assertEqual(os.pread(self.aux_pin_fd, 1, 0), b"0")
        self.claim()
        self.assertNotEqual(self.enable_aux().status, 0)
        self.assertEqual(self.owner_command(Op.RELEASE).status, 0)
        self.assertNotEqual(self.enable_aux().status, 0)
        self.assertNotEqual(self.cycle_aux(), old)
        self.assertNotEqual(self.enable_aux(epoch=old).status, 0)
        self.assertTrue(self.enable_aux().aux_permit)
        self.assertEqual(os.pread(self.aux_pin_fd, 1, 0), b"1")
        self.assertNotEqual(self.enable_aux().status, 0)
        self.edges(off=[25])
        self.client.command(Op.READ)
        self.edges(on=[25])
        self.assertNotEqual(self.owner_command(Op.CLAIM, 1000, 1).status, 0)
        self.pod_request(Request(PodOp.STOP))
        self.assertEqual(os.pread(self.aux_pin_fd, 1, 0), b"0")
        self.assertNotEqual(self.enable_aux().status, 0)
        self.assertNotEqual(self.owner_command(Op.CLAIM, 1000, 1).status, 0)
        self.cycle_aux()
        self.assertTrue(self.enable_aux().aux_permit)
        self.assertFalse(self.client.command(Op.STOP).aux_permit)
        self.assertEqual(os.pread(self.aux_pin_fd, 1, 0), b"0")
        self.assertNotEqual(self.enable_aux().status, 0)

    def test_normal_pod_release_precedes_aux_cut_at_completed_hold(self):
        self.pod.terminate()
        self.pod.wait(timeout=2)
        plant = self.enterContext(tempfile.TemporaryFile())
        rails = self.enterContext(tempfile.TemporaryFile())
        os.pwrite(rails.fileno(), bytes([9]), 0)
        self.pod = subprocess.Popen(
            [
                HERE.parent / "firmware/build/pod-emulator",
                "--axis",
                "9",
                "--plant-fd",
                str(plant.fileno()),
                "--rail-fd",
                str(rails.fileno()),
                "--aux-permit-fd",
                str(self.aux_pin_fd),
            ],
            pass_fds=(plant.fileno(), rails.fileno(), self.aux_pin_fd),
            stdin=self.down,
            stdout=self.down,
        )
        self.cycle_aux()
        self.assertTrue(self.enable_aux(ttl=800).aux_permit)
        base = self.pod_request(Request(PodOp.READ))
        self.assertEqual(base.vm_mv, 12000)
        owner = self.pod_request(Request(PodOp.CLAIM, base.boot, base.owner, 791, 700))
        self.pod_request(
            Request(PodOp.REFERENCE, base.boot, owner.owner, 1, -60, 60, 1)
        )
        self.pod_request(Request(PodOp.MOVE, base.boot, owner.owner, 2, 15, 2))
        until = time.monotonic() + 0.4
        while time.monotonic() < until:
            hold = self.pod_request(Request(PodOp.READ))
            if hold.mode == 6:
                break
            time.sleep(0.002)
        self.assertEqual((hold.mode, hold.permit, hold.vm_mv), (6, True, 12000))
        done = self.pod_request(Request(PodOp.RELEASE, base.boot, owner.owner, 3))
        self.assertEqual(
            (done.mode, done.permit, done.fault, done.vm_mv), (0, False, 0, 12000)
        )
        self.assertEqual(os.pread(self.aux_pin_fd, 1, 0), b"0")
        time.sleep(0.01)
        off = self.pod_request(Request(PodOp.READ))
        self.assertEqual(
            (off.mode, off.vm_mv, off.fault, off.encoder), (0, 0, 0, done.encoder)
        )
        self.assertNotEqual(self.enable_aux().status, 0)

    def test_aux_active_success_renews_and_read_expiry_chain_loss_and_shutdown_cut(
        self,
    ):
        self.cycle_aux()
        self.assertTrue(self.enable_aux(ttl=250).aux_permit)
        reply = self.pod_request(Request(PodOp.READ))
        time.sleep(0.12)
        self.pod_request(Request(PodOp.CLAIM, reply.boot, reply.owner, 99, 500))
        time.sleep(0.15)
        self.assertTrue(self.client.command(Op.READ).aux_permit)
        for _ in range(6):
            self.pod_request(Request(PodOp.READ))
            time.sleep(0.025)
        self.assertEqual(os.pread(self.aux_pin_fd, 1, 0), b"0")
        self.assertNotEqual(self.enable_aux().status, 0)
        self.cycle_aux()
        self.assertTrue(self.enable_aux().aux_permit)
        self.edges(off=[1])
        self.assertFalse(self.client.command(Op.READ).aux_permit)
        self.edges(on=[1])
        self.assertNotEqual(self.enable_aux().status, 0)
        self.cycle_aux()
        self.assertTrue(self.enable_aux().aux_permit)
        self.proc.terminate()
        self.proc.wait(timeout=2)
        self.assertEqual(os.pread(self.aux_pin_fd, 1, 0), b"0")

    def test_wrong_but_crc_valid_aux_reply_does_not_escape_bridge(self):
        self.cycle_aux()
        self.assertTrue(self.enable_aux().aux_permit)
        self.pod.terminate()
        self.pod.wait(timeout=2)
        q = Request(PodOp.READ, sequence=12345).encode()

        def wrong_reply():
            if not select.select([self.down], [], [], 0.5)[0]:
                return
            data = b""
            while len(data) < 32:
                data += os.read(self.down, 32 - len(data))
            r = bytearray(64)
            r[:4] = b"TR\x01\x01"
            r[4:8] = data[12:16]
            r[60:62] = struct.pack("<H", int.from_bytes(data[30:], "little") ^ 1)
            r[62:] = struct.pack("<H", crc_hqx(r[:62], 0xFFFF))
            os.write(self.down, r)

        peer = threading.Thread(target=wrong_reply)
        peer.start()
        os.write(self.client.serial.fd, q)
        self.assertFalse(select.select([self.client.serial.fd], [], [], 0.10)[0])
        peer.join(timeout=1)
        self.assertFalse(peer.is_alive())
        self.assertEqual(os.pread(self.aux_pin_fd, 1, 0), b"0")
        self.assertNotEqual(self.enable_aux().status, 0)

    def test_reject_wrong_response_tag_and_corrupt_requests(self):
        self.state = self.client.command(Op.READ, sequence=99)
        q = encode(Op.READ, sequence=99)
        self.assertIsNone(decode(q, bytes(64)))
        bad = q[:-1] + bytes([q[-1] ^ 1])
        os.write(self.client.serial.fd, bad)
        self.assertFalse(select.select([self.client.serial.fd], [], [], 0.03)[0])
        self.assertEqual(self.client.command(Op.READ, sequence=100).status, 0)


if __name__ == "__main__":
    unittest.main()
