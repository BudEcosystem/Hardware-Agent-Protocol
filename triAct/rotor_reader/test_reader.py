"""Run with python -m triAct.rotor_reader.test_reader [--receipt PATH]."""

import argparse
import asyncio
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import tempfile
import unittest

from bhms.client import Client
from .endpoint import build_server
from .fixture import fixture_profile, native_reader
from .reader import LSB, STEP, WitnessError, measured, require_fresh
from .registration import verify_registration

UID = "19" * 12
C = fixture_profile("AX03", UID)
REPORT = {}


def samples(theta, other=None):
    raw = [
        round((v % 360) / LSB) % 4096
        for v in (11.25 + theta, 22.50 - (theta if other is None else other))
    ]
    return [
        dict(
            die=("bottom", "top")[i % 2],
            raw=raw[i % 2],
            status=39,
            at_us=1000 + (i // 2) * 5100 + (i % 2) * 100,
        )
        for i in range(6)
    ]


class ReaderTests(unittest.TestCase):
    def test_all_mechanical_bins_and_common_mode_floor(self):
        worst = 0
        for j in range(160):
            o = measured(samples(j * STEP), C)
            self.assertEqual((o["mechanical_bin"], o["phase_index"]), (j, j % 32))
            self.assertGreaterEqual(
                o["error_deg"], C.shared_error_deg + C.top_error_deg + LSB / 2 - 1e-10
            )
            worst = max(worst, o["error_deg"])
        for v in (-0.35, 0, 0.35, 359.65):
            self.assertEqual(measured(samples(v), C)["mechanical_bin"], 0)
        REPORT["mechanical_bins_checked"] = 160
        REPORT["max_synthetic_center_error_bound_deg"] = worst

    def test_unobservable_and_failed_samples(self):
        cases = {
            "boundary": samples(STEP / 2),
            "different_mechanical_bin_same_electrical": samples(0, 72),
            "different_mechanical_bin": samples(0, STEP),
            "disjoint_within_one_bin": samples(-0.5, 0.5),
        }
        for k in (
            "weak_field",
            "conversion_moving",
            "conversion_duplicate",
            "wrong_bus",
            "short",
            "too_slow",
            "bad_raw",
        ):
            cases[k] = samples(0)
        cases["weak_field"][2]["status"] = 0x37
        cases["conversion_moving"][4]["raw"] += 10
        cases["conversion_duplicate"][2]["at_us"] = 1050
        cases["wrong_bus"][3]["die"] = "bottom"
        cases["short"].pop()
        cases["too_slow"][-1]["at_us"] = 74000
        cases["bad_raw"][0]["raw"] = 4096
        for key, rows in cases.items():
            with self.subTest(key), self.assertRaises(WitnessError):
                measured(rows, C)
        REPORT["raw_refusals"] = list(cases)

    def test_per_die_periodic_map_and_folded_map(self):
        table = tuple(3 * math.sin(i * math.tau / 32) for i in range(32))
        c = replace(C, bottom_correction_deg=table)
        c.check()
        self.assertGreater(c.quantization("bottom"), LSB / 2)
        self.assertAlmostEqual(c.angle("bottom", 1024), 90 + 3 - 11.25)
        self.assertLess(abs(c.angle("bottom", 4095) - c.angle("bottom", 0)), 0.1)
        with self.assertRaises(WitnessError):
            replace(C, top_correction_deg=(0, 100, 0, 100, 0, 100, 0, 100)).check()
        with self.assertRaises(WitnessError):
            replace(C, shared_error_deg=1.1).check()

    def test_physical_registration_requires_referenced_held_out_evidence(self):
        c = replace(C, evidence="physical")
        rows = []
        for b in range(160):
            r = samples(b * STEP)
            for approach in ("CW", "CCW"):
                rows.append(
                    dict(
                        mechanical_bin=b,
                        winding_index=b % 32,
                        gauge_deg=b * STEP,
                        approach=approach,
                        bottom_raw=r[0]["raw"],
                        top_raw=r[1]["raw"],
                    )
                )
        rec = {
            k: getattr(c, k)
            for k in (
                "axis",
                "reader_uid",
                "head_uid",
                "pod_uid",
                "mount_id",
                "calibration_id",
            )
        }
        rec.update(
            schema="triact.rotor-registration/1",
            gauge_id="TEST-GAUGE",
            electrical_phase_reference_id="TEST-WINDINGS",
            operating_envelope="unit-test only",
            held_out_run_id="test-2",
            shared_bound_deg=0.07,
            observations=rows,
        )

        def verify(r):
            blob = json.dumps(r).encode()
            verify_registration(
                replace(c, gauge_record_sha256=hashlib.sha256(blob).hexdigest()), blob
            )

        verify(rec)
        for key in (
            "direction",
            "reference",
            "residual",
            "wrong_mount",
            "missing_hash",
        ):
            bad = deepcopy(rec)
            if key == "direction":
                bad["observations"].pop()
            if key == "reference":
                bad["observations"][1]["winding_index"] = 22
            if key == "residual":
                bad["observations"][13]["top_raw"] += 12
            if key == "wrong_mount":
                bad["mount_id"] = "wrong"
            with self.subTest(key), self.assertRaises(WitnessError):
                if key == "missing_hash":
                    verify_registration(c, None)
                else:
                    verify(bad)

    def test_source_continuity_fences_wire_identity_and_clock_failures(self):
        class Inject:
            def __init__(self, target):
                self.target = target
                self.patch = None

            def query(self, challenge):
                raw = self.target.query(challenge)
                return self.patch(raw) if self.patch else raw

            def close(self):
                self.target.close()

        with tempfile.TemporaryDirectory() as t:
            for fault in (
                "wrong_head",
                "head_vanished",
                "boot",
                "skip",
                "old_samples",
                "wrong_evidence",
                "challenge",
            ):
                with (
                    self.subTest(fault),
                    native_reader(t, lambda: 0, axis="AX03", pod_uid=UID) as r,
                ):
                    plug = Inject(r.transport)
                    r.transport = plug
                    first = r.observe("09" * 16)

                    def tamper(raw):
                        if fault == "old_samples":
                            raw["samples"] = first["samples"]
                        elif fault == "head_vanished":
                            raw.pop("head_uid")
                            raw.pop("samples")
                            raw["error"] = {"code": "head-identity"}
                        else:
                            name, val = {
                                "wrong_head": ("head_uid", "a" * 12),
                                "boot": ("boot_id", "0" * 15 + "a"),
                                "skip": ("sequence", 8),
                                "wrong_evidence": ("evidence", "physical"),
                                "challenge": ("challenge", "f" * 32),
                            }[fault]
                            raw[name] = val
                        return raw

                    plug.patch = tamper
                    with self.assertRaises(WitnessError):
                        r.observe("19" * 16)
                    self.assertTrue(r.fenced)
                    plug.patch = None
                    with self.assertRaises(WitnessError):
                        r.observe("31" * 16)
        REPORT["wire_session_fences"] = [
            "head swap",
            "head loss",
            "boot",
            "sequence gap",
            "old acquisition",
            "source class",
            "challenge mismatch",
        ]

    def test_two_independent_native_services_and_checked_history(self):
        async def work(directory):
            with ExitStack() as stack:
                services = []
                coords = [18.0, -STEP]
                for n, axis in enumerate(("AX03", "AX04")):
                    r = stack.enter_context(
                        native_reader(
                            directory,
                            lambda n=n: coords[n],
                            axis=axis,
                            pod_uid=f"{n + 1:024x}",
                        )
                    )
                    url = "unix:" + str(Path(directory) / (axis + ".sock"))
                    h = await build_server(r, Path(directory) / "history").listen(url)
                    services.append((r, h, await Client.connect(url, strict=True)))

                async def read(n, key, challenge):
                    c = services[n][2]
                    op = (
                        await c.actions_invoke(
                            "rotor-phase",
                            "observe_rotor_phase",
                            {"challenge": challenge},
                            operation_key=key,
                            wait_ms=600,
                        )
                    ).operation
                    while not op.settled:
                        op = (await c.operations_wait(op.operation_id, 600)).operation
                    return op

                try:
                    issued = [f"{n + 11:032x}" for n in range(2)]
                    ops = await asyncio.gather(
                        *(read(n, "first", issued[n]) for n in range(2))
                    )
                    live = []
                    for n, op in enumerate(ops):
                        self.assertEqual(op.state, "completed", op.error)
                        o = op.result
                        r = services[n][0]
                        require_fresh(
                            o,
                            challenge=issued[n],
                            calibration=r.calibration,
                            reader_boot=r.boot,
                            service_epoch=r.service_epoch,
                        )
                        self.assertEqual(
                            (o["mechanical_bin"], o["phase_index"]),
                            ((8, 8), (159, 31))[n],
                        )
                        live.append(o)
                    r = services[0][0]
                    o = live[0]
                    for k, kwargs in [
                        ("nonce", dict(challenge="ee" * 16)),
                        ("source", dict(calibration=services[1][0].calibration)),
                        ("old_sequence", dict(after_sequence=o["sequence"])),
                        ("expired", dict(now_ns=o["valid_until_monotonic_ns"] + 1)),
                        ("service", dict(service_epoch="ed" * 16)),
                        ("boot", dict(reader_boot="ff" * 8)),
                    ]:
                        with self.subTest(k), self.assertRaises(WitnessError):
                            require_fresh(
                                o,
                                **dict(
                                    {
                                        "challenge": issued[0],
                                        "calibration": r.calibration,
                                    },
                                    **kwargs,
                                ),
                            )
                    fake = deepcopy(o)
                    fake["phase_index"] = 4
                    with self.assertRaises(WitnessError):
                        require_fresh(
                            fake, challenge=issued[0], calibration=r.calibration
                        )
                    replay = await read(0, "first", issued[0])
                    self.assertEqual(replay.result, o)
                    self.assertEqual(r.sequence, 1)
                    duplicate = await read(0, "new-key", issued[0])
                    self.assertEqual(duplicate.state, "failed")
                    coords[0] = STEP / 2
                    boundary = await read(0, "boundary", "de" * 16)
                    self.assertEqual(boundary.state, "failed")
                    coords[0] = 72
                    moved = await read(0, "after", "ad" * 16)
                    self.assertEqual(moved.result["mechanical_bin"], 32)
                    self.assertEqual(moved.result["phase_index"], 0)
                    REPORT["two_concurrent_services"] = live
                    REPORT["historical_key_repeated_without_acquisition"] = True
                    REPORT["fresh_observations_after_refusal"] = moved.result[
                        "sequence"
                    ]
                finally:
                    for _, h, c in services:
                        await c.close()
                        await h.close()

        with tempfile.TemporaryDirectory() as t:
            asyncio.run(work(t))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--receipt", type=Path)
    a = p.parse_args()
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(ReaderTests)
    )
    if not result.wasSuccessful():
        raise SystemExit(1)
    if a.receipt:
        root = Path(__file__).parent
        files = list(root.glob("*.py")) + [
            root / "bridge" / name
            for name in (
                "bridge.c",
                "pico.c",
                "native.c",
                "bridge.h",
                "build/rotor-bridge-native",
                "review/rotor-bridge-rp2040.bin",
            )
        ]
        REPORT["sha256"] = {
            str(f.relative_to(root)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in files
        }
        REPORT.update(
            schema="triact.rotor-reader-test/1",
            evidence="fixture",
            test_count=result.testsRun,
        )
        a.receipt.write_text(json.dumps(REPORT, indent=2) + "\n")
