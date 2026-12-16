"""AX08 optical proof via the native controller rack, independent optical seat and external MCP."""

import asyncio
from contextlib import AsyncExitStack
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
from . import beam_path
from .test_field_optics import ClientSession, RuledField, installed_field

if ClientSession:
    from mcp import StdioServerParameters
    from mcp.client.stdio import stdio_client


BLACK = [64, 68, 65, 66]


def qualification(split):
    return dict(
        qualification_id="calibrated-splitter" if split else "calibrated-dark-detent",
        dark_calibration_id="fixture-shutter-dark-12bit",
        camera_id="opaque/Test_2",
        serial="GEMKO-TEST-0001",
        width=160,
        height=160,
        resolution_index=0,
        slide_ids=["ruled-reference"],
        dry_objective=10,
        stationary_windows={k: [-3, 3] for k in beam_path.STILL},
        settle_ms=75,
        valid_bits=12,
        fourcc="RGGB",
        exposure_us=9876,
        gain_pct=106,
        black_counts=BLACK,
        dark_uncertainty_counts=3,
        min_camera_signal_fraction=0.18,
        near_dark_ratio=0.03,
        max_repeat_fraction=0.025,
        max_return_fraction=0.05,
        ocular_ratio_range=[0.16, 0.24] if split else [0, 0.025],
    )


class SelectorPlant(RuledField):
    """Dark-referenced sensor response follows native AX08 emitted STEP pulses, independent of the orchestration."""

    def __init__(self, rack, residual):
        super().__init__(rack)
        self.residual = residual
        self.fault = None
        self.visited_ocular = False
        self.black = np.tile(
            np.array(BLACK).reshape(2, 2), (self.size // 2, self.size // 2)
        )
        y, x = np.indices((self.size, self.size))
        self.field = (1920 + 960 * np.tanh(2.3 * np.cos(2 * np.pi * x / 20))) * (
            1 - 0.06 * ((y - 80) / 80) ** 2
        )

    def __call__(self, seq):
        encoder = self.pulses(8)
        if encoder not in (0, 16):
            raise RuntimeError("Fixture exposed the selector between detents.")
        optical_gain = self.residual if encoder == 16 else 1.0
        if self.fault == "stuck":
            optical_gain = 1.0
        if self.fault == "blocked":
            optical_gain = 0.0
        if self.fault == "opaque" and encoder == 16:
            optical_gain = 0.0
        if self.fault == "bright-scatter" and encoder == 16:
            pattern = np.full_like(self.field, np.median(self.field))
        else:
            pattern = self.field
        if self.fault == "return-dark":
            if encoder == 16:
                self.visited_ocular = True
            elif self.visited_ocular:
                optical_gain = 0.0
        if self.fault == "local-leak" and encoder == 16:
            pattern = pattern.copy()
            pattern[:, 40:44] *= 3
        raw = (
            np.rint(
                self.black
                + optical_gain * pattern
                + np.random.default_rng(seq).normal(0, 1.5, pattern.shape)
            )
            .clip(0, 4095)
            .astype("<u2")
            .tobytes()
        )
        self.records[hashlib.sha256(raw).hexdigest()] = dict(
            sequence=seq,
            selector_pulses=encoder,
            other_spindles={
                f"AX{i:02}": self.pulses(i) for i in (1, 2, 3, 4, 5, 6, 7, 9)
            },
            supplied_port=int.from_bytes(
                os.pread(self.rack.rails.fileno(), 1, 0), "little"
            ),
        )
        if self.unseat and encoder == 16:
            self.unseat()
        return raw


class SelectorRules(unittest.TestCase):
    def test_phase_dark_band_and_selector_profile(self):
        axes = {f"AX{i:02}": {} for i in range(1, 10)}
        axes["AX05"]["settings"] = {"10": 0}
        axes["AX08"]["settings"] = {"ocular": 16, "camera": 0}
        cfg = qualification(True)
        self.assertEqual(beam_path.profiles(cfg, axes), [cfg])
        for damage in (
            {"black_counts": [60]},
            {"ocular_ratio_range": [0.01, 0.2]},
            {"dark_calibration_id": ""},
            {"stationary_windows": {}},
            {"gain_pct": 0},
        ):
            with self.assertRaises(ValueError):
                beam_path.profiles(dict(cfg, **damage), axes)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            beam_path.profiles([cfg, cfg], axes)


class SelectorCommissionedRun(unittest.IsolatedAsyncioTestCase):
    async def bench(self, stack, root, residual, split):
        field, seat, api, rid, origin = await installed_field(
            stack,
            root,
            optical_plant=lambda rack: SelectorPlant(rack, residual),
            instrument_options={"beam_path_check": qualification(split)},
        )
        channel = await stack.enter_async_context(
            stdio_client(
                StdioServerParameters(
                    command=sys.executable,
                    args=["-m", "triAct.console.agent_stdio", "--url", origin],
                ),
                errlog=stack.enter_context(open(os.devnull, "w")),
            )
        )
        session = await stack.enter_async_context(ClientSession(*channel))
        await session.initialize()

        async def probe(key):
            return await session.call_tool(
                "verify_beam_path",
                dict(
                    run_id=rid,
                    key=key,
                    reason="Measure the camera port at each physical selector detent.",
                ),
            )

        return field, seat, api, rid, probe

    def inspect(self, root, rid, field, reply, finding):
        self.assertFalse(reply.isError, str(reply.content[:1])[:600])
        out = reply.structuredContent["result"]
        proof = out["beam_path_check"]
        self.assertEqual(proof["evidence"], "fixture")
        self.assertEqual(proof["assessment"]["finding"], finding)
        self.assertEqual(proof["final_detent"], "camera")
        self.assertEqual(field.pulses(8), 0)
        self.assertEqual(proof["barrel"]["barrel_id"], "Barrel-10-A")
        self.assertEqual(len({s["frame_id"] for s in proof["samples"]}), 6)
        self.assertEqual(len({s["operation_id"] for s in proof["samples"]}), 6)
        self.assertTrue(
            all(
                m["pod_axis"] == "AX08" and m["result"]["vm_off_mv"] < 1000
                for m in proof["moves"]
            )
        )
        for sample in proof["samples"]:
            fid = sample["frame_id"]
            raw = (root / "camera/frames" / fid / "sensor.raw").read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            trace = field.records[sha]
            expected = 0 if sample["detent"] == "camera" else 16
            self.assertEqual(
                (
                    sample["sha256"],
                    sample["spindle"]["absolute_pulses"],
                    trace["selector_pulses"],
                    trace["supplied_port"],
                ),
                (sha, expected, expected, 0),
            )
            self.assertEqual(set(trace["other_spindles"].values()), {0})
            array = np.load(
                root / "runs" / rid / sample["raw_frame"], allow_pickle=False
            )
            self.assertEqual(array.tobytes(), raw)
            meta = json.loads(
                (root / "runs" / rid / "raw" / (fid + ".json")).read_text()
            )
            self.assertEqual(meta["selector_probe"], sample["detent"])
            self.assertEqual(meta["objective_identity"]["pixel_sha256"], sha)
            self.assertEqual(
                meta["objective_identity"]["before"]["seat_epoch"],
                meta["objective_identity"]["after"]["seat_epoch"],
            )
            self.assertEqual(
                meta["stage_reference"]["custody"]["stage"], "ruled-reference"
            )
        preview = next(v for v in reply.content if v.type == "image")
        self.assertEqual(
            base64.b64decode(preview.data),
            (root / "runs" / rid / proof["samples"][-1]["frame"]).read_bytes(),
        )
        return proof

    @unittest.skipUnless(ClientSession, "Install MCP for external stdio integration.")
    async def test_splitter_stuck_blocked_scatter_and_seat_loss(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            field, seat, api, rid, probe = await self.bench(st, root, 0.20, True)
            # Ocular is an opt-in exception for this exact action; ordinary stage registration still refuses it.
            await api.command(
                rid,
                "eyeward",
                "optic",
                "Inspect the eyepiece selector.",
                control="beam_path",
                value="ocular",
            )
            with self.assertRaisesRegex(ValueError, "camera beam path"):
                await api.command(
                    rid,
                    "reject-stage",
                    "stage_frame",
                    "Check the camera-only reference guard.",
                )
            split = self.inspect(
                root, rid, field, await probe("split"), "residual_camera_image"
            )
            self.assertEqual(split["status"], "confirmed")
            self.assertEqual(split["initial_detent"], "ocular")
            self.assertEqual(len(split["moves"]), 3)
            for lo, hi in split["assessment"]["ocular_over_camera_by_phase"]:
                self.assertLessEqual(lo, 0.20)
                self.assertGreaterEqual(hi, 0.20)
            seq = len(field.records)
            replay = await probe("split")
            self.assertEqual(
                replay.structuredContent["result"]["beam_path_check"], split
            )
            self.assertEqual(len(field.records), seq)
            cases = {}
            for fault, finding in [
                ("stuck", "no_camera_attenuation"),
                ("opaque", "expected_residual_missing"),
                ("bright-scatter", "residual_target_unresolved"),
                ("blocked", "camera_signal_low"),
                ("return-dark", "camera_return_signal_low"),
                ("local-leak", "nonuniform_transmission"),
            ]:
                field.fault = fault
                proof = self.inspect(root, rid, field, await probe(fault), finding)
                self.assertEqual(proof["status"], "inconclusive")
                cases[fault] = proof
            memory = (
                await api.command(
                    rid,
                    "memory",
                    "recall",
                    "Look up witnessed selector behavior.",
                    topic="optics.beam_path",
                )
            )["observations"]
            self.assertEqual(len(memory), 1)
            self.assertEqual(
                memory[0]["evidence"][0]["samples"][-1]["sha256"],
                split["samples"][-1]["sha256"],
            )
            field.fault = None
            field.unseat = lambda: setattr(seat, "fault", "unseated")
            interrupted = await probe("lost-barrel")
            self.assertTrue(interrupted.isError)
            self.assertEqual(field.pulses(8), 16)
            self.assertEqual(os.pread(field.rack.rails.fileno(), 1, 0), b"\0")
            (q,) = (root / "runs" / rid / "quarantine").glob("*.json")
            quarantine = json.loads(q.read_text())
            self.assertEqual(quarantine["state"]["status"], "quarantined")
            self.assertEqual(quarantine["selector_probe"], "ocular")
            if destination := os.environ.get("TRIACT_SELECTOR_REVIEW"):
                dest = Path(destination) / "splitter"
                dest.mkdir(parents=True, exist_ok=False)
                (dest / "receipt.json").write_text(json.dumps(split, indent=2) + "\n")
                (dest / "faults.json").write_text(
                    json.dumps(
                        dict(
                            assessment={k: v["assessment"] for k, v in cases.items()},
                            evidence="fixture",
                            quarantined=quarantine,
                            native_firmware=field.rack.digest,
                        ),
                        indent=2,
                    )
                    + "\n"
                )
                for i in (0, 2, 5):
                    sample = split["samples"][i]
                    (dest / (sample["phase"] + ".raw")).write_bytes(
                        (
                            root / "camera/frames" / sample["frame_id"] / "sensor.raw"
                        ).read_bytes()
                    )
                (dest / "returned.png").write_bytes(
                    (root / "runs" / rid / split["samples"][-1]["frame"]).read_bytes()
                )

    @unittest.skipUnless(ClientSession, "Install MCP for external stdio integration.")
    async def test_lost_custody_quarantines_only_the_affected_exposure(self):
        from triAct.loader.endpoint import SENSOR

        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            field, seat, _, rid, probe = await self.bench(st, root, 0.20, True)

            def remove_material():
                source = root / "contacts"
                bits = int(source.read_text())
                bits &= ~(1 << SENSOR.index("stage_glass"))
                bits |= 1 << SENSOR.index("stage_empty")
                temp = root / "independent-handoff.tmp"
                temp.write_text(str(bits))
                temp.replace(source)

            field.unseat = remove_material
            got = await probe("lost-custody")
            self.assertTrue(got.isError)
            self.assertIn("quarantined", str(got.content).lower())
            self.assertEqual(field.pulses(8), 16)
            self.assertIsNone(seat.fault)
            (evidence,) = (root / "runs" / rid / "quarantine").glob("*.json")
            record = json.loads(evidence.read_text())
            self.assertEqual(record["selector_probe"], "ocular")
            self.assertEqual(
                record["stage_before"]["custody"]["stage"], "ruled-reference"
            )
            raw = (
                root / "camera/frames" / record["frame_id"] / "sensor.raw"
            ).read_bytes()
            self.assertEqual(record["pixel_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertFalse(
                (root / "runs" / rid / "raw" / (record["frame_id"] + ".npy")).exists()
            )
            self.assertEqual(
                len(list((root / "runs" / rid / "frames").glob("*.png"))), 2
            )
            if destination := os.environ.get("TRIACT_SELECTOR_REVIEW"):
                dest = Path(destination) / "custody"
                dest.mkdir(parents=True, exist_ok=False)
                (dest / "quarantine.json").write_text(
                    json.dumps(record, indent=2) + "\n"
                )

    @unittest.skipUnless(ClientSession, "Install MCP for external stdio integration.")
    async def test_dark_port_and_explicit_stop(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            field, _, api, rid, probe = await self.bench(st, root, 0.003, False)
            proof = self.inspect(
                root, rid, field, await probe("dark"), "camera_port_suppressed"
            )
            self.assertEqual(proof["status"], "confirmed")
            self.assertEqual(len(proof["moves"]), 2)
            stopped = asyncio.create_task(probe("cancel-on-ocular"))
            async with asyncio.timeout(10):
                while (
                    field.pulses(8) != 16
                    or os.pread(field.rack.rails.fileno(), 1, 0) != b"\0"
                ):
                    await asyncio.sleep(0.005)
            await api.request(api.path(rid) + "/stop", {})
            reply = await stopped
            self.assertTrue(reply.isError)
            self.assertEqual(field.pulses(8), 16)
            self.assertEqual(os.pread(field.rack.rails.fileno(), 1, 0), b"\0")
            if destination := os.environ.get("TRIACT_SELECTOR_REVIEW"):
                dest = Path(destination) / "dark"
                dest.mkdir(parents=True, exist_ok=False)
                (dest / "receipt.json").write_text(json.dumps(proof, indent=2) + "\n")
                events = [
                    json.loads(line)
                    for line in (root / "runs" / rid / "events.jsonl")
                    .read_text()
                    .splitlines()
                ]
                interrupted = next(
                    e["beam_path_interruption"]
                    for e in events
                    if "beam_path_interruption" in e
                )
                (dest / "stop.json").write_text(
                    json.dumps(
                        dict(
                            evidence="fixture",
                            interruption=interrupted,
                            native_selector_pulses=field.pulses(8),
                            supplied_port=0,
                        ),
                        indent=2,
                    )
                    + "\n"
                )
