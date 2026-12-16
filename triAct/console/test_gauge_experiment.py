"""Two physically marked slides through real stdio, loader, nine pod cores and camera services."""

import asyncio
from contextlib import AsyncExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np
from triAct.camera.test_camera import Double
from triAct.loader.identity.fixture import MATERIAL
from .gauge_experiment import call, compare
from .gauge_measurement import match_glass, standards
from .test_objective_registration import fixture_registration
from .test_slide_identity import installed_label_fixture, ClientSession

if ClientSession:
    from mcp import StdioServerParameters
    from mcp.client.stdio import stdio_client


class GlassPlant:
    size = 320
    spacings = {MATERIAL[0]: 80.0, MATERIAL[1]: 98.4}

    def __init__(self):
        self.acquisitions = []
        self.fault = None
        self.after_pull = None

    def camera(self, physical):
        self.physical = physical
        return Double(size=(self.size, self.size), frame_source=self.expose)

    async def register(self, st, root, cfg, rack):
        for i in range(6, 10):
            state = rack.connection.port(i).read()
            cfg["axes"][f"AX{i:02}"] = dict(uid=state.uid, boot=state.boot)
        cfg["axes"]["AX05"]["settings"] = {"10": 0, "40": 40}
        cfg["axes"]["AX08"]["settings"] = {"camera": 0, "ocular": 16}
        cfg["gauge_standards"] = [
            dict(
                slide_uid=u,
                certificate="fixture gauge " + u,
                division_um=10.0,
                division_uncertainty_um=0.025,
            )
            for u in self.spacings
        ]
        self.seat, cfg["objective_reader"] = await fixture_registration(
            st, root, {**cfg, "ports": root / cfg["ports"]}, rack
        )

    def expose(self, seq):
        state = self.physical
        rack = state["rack"]
        turret = int.from_bytes(
            os.pread(rack.plants[5].fileno(), 8, 0), "little", signed=True
        )
        lens = {0: 10, 40: 40}.get(turret)
        uid = state["landed"]
        size = self.size
        yy, xx = np.indices((size, size))
        scale = (lens or 10) / 10
        spacing = self.spacings.get(uid, 0)
        alpha = np.deg2rad(4.5)
        # Native photosite coordinates projected onto a mildly rotated etched slide.
        # Slightly different physical slide placement prevents a shared field template.
        cx = size / 2 + (3 if uid == MATERIAL[0] else -4)
        cy = size / 2
        u = ((xx - cx) * np.cos(alpha) + (yy - cy) * np.sin(alpha)) / scale
        v = (-(xx - cx) * np.sin(alpha) + (yy - cy) * np.cos(alpha)) / scale
        if self.fault == "shift" and len(self.acquisitions) % 2:
            u = u - 6
        ink = np.zeros_like(u)

        def solid(distance):
            # distance inside the shape; smooth edge width in native photosites
            return np.clip(distance * scale / 1.4 + 0.5, 0, 1)

        if spacing:
            for centre in (-spacing / 2, spacing / 2):
                r = np.hypot(u - centre, v + 28)
                ink = np.maximum(ink, solid(np.minimum(11 - r, r - 6)))
            baseline = 41
            ink = np.maximum(
                ink, solid(np.minimum(126 - np.abs(u), 1.2 - np.abs(v - baseline)))
            )
            for tick in range(-7, 8):
                length = 22 if tick % 5 == 0 else 13
                tick_area = np.minimum(
                    1.4 - np.abs(u - 16 * tick),
                    np.minimum(v - (baseline - length), baseline - v),
                )
                ink = np.maximum(ink, solid(tick_area))
        if self.fault == "blank":
            ink[:] = 0
        field = (0.94 + 0.06 * xx / size) * (2750 - 1960 * ink)
        gains = np.array([[0.90, 1.0], [0.985, 0.83]])[yy % 2, xx % 2]
        raw = (
            np.rint(
                90
                + field * gains
                + np.random.default_rng(seq).normal(0, 3, field.shape)
            )
            .clip(0, 4095)
            .astype("<u2")
            .tobytes()
        )
        self.acquisitions.append(
            dict(
                seq=seq,
                uid=uid,
                lens=lens,
                sha256=hashlib.sha256(raw).hexdigest(),
                selected_motor=int.from_bytes(
                    os.pread(rack.rails.fileno(), 1, 0), "little"
                ),
            )
        )
        if self.after_pull:
            self.after_pull()
        return raw


class GaugeExperiment(unittest.IsolatedAsyncioTestCase):
    def test_scale_certificate_and_physical_identity_are_required(self):
        r = dict(
            slide_uid=MATERIAL[0],
            certificate="glass-1",
            division_um=10,
            division_uncertainty_um=0.02,
        )
        for bad in [
            dict(r, division_um=0),
            dict(r, division_uncertainty_um=float("nan")),
            dict(r, certificate=""),
        ]:
            with self.assertRaises(ValueError):
                standards([bad])
        with self.assertRaises(ValueError):
            standards([r, r])
        label = dict(
            source_slot=1,
            slot_alias="shelf-01",
            loader_revision=1,
            controller_boot="x",
            custody_epoch="y",
            cassette_id="C",
            registration_id="R",
        )
        custody = dict(label, stage="shelf-01", slots=[""] * 6, revision=1)
        match_glass(label, custody)
        for k, v in dict(
            revision=3, stage="shelf-02", controller_boot="new", registration_id="other"
        ).items():
            with self.assertRaises(ValueError):
                match_glass(label, dict(custody, **{k: v}))

    @unittest.skipUnless(ClientSession, "optional MCP package")
    async def test_two_slides_fallback_return_replay_and_custody(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            plant = GlassPlant()
            _, hand, _, _, api, origin = await installed_label_fixture(
                st, root, configure_gauge=plant
            )
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            log = st.enter_context(open(os.devnull, "w"))
            chan = await st.enter_async_context(stdio_client(params, errlog=log))
            client = await st.enter_async_context(ClientSession(*chan))
            await client.initialize()
            started = await call(
                client,
                "open_session",
                backend="installed",
                cassette=True,
                goal="Compare the ring separation on two marked gauge slides.",
            )
            rid = started["id"]

            async def contact_sequence():
                for move, slot in [
                    (True, 1),
                    (False, 1),
                    (True, 1),
                    (False, 1),
                    (True, 2),
                    (False, 2),
                ]:
                    await hand(move, slot)

            async with asyncio.TaskGroup() as group:
                group.create_task(contact_sequence())
                task = group.create_task(
                    compare(client, rid, MATERIAL[:2], [40, 10], 1.0)
                )
            result = task.result()
            self.assertEqual(result["status"], "measured", result)
            self.assertEqual([s["returned_revision"] for s in result["steps"]], [2, 6])
            self.assertEqual([s["objective"] for s in result["measurements"]], [10, 10])
            self.assertTrue(
                all(
                    [a["status"] for a in s["attempts"]]
                    == ["inconclusive", "confirmed"]
                    for s in result["steps"]
                )
            )
            self.assertAlmostEqual(result["difference_um"], 11.5, delta=0.4)
            self.assertTrue(0 < result["difference_standard_uncertainty_upper_um"] < 2)
            self.assertTrue(all(a["selected_motor"] == 0 for a in plant.acquisitions))
            prior = len(plant.acquisitions)
            self.assertEqual(
                await compare(client, rid, MATERIAL[:2], [40, 10], 1.0), result
            )
            self.assertEqual(len(plant.acquisitions), prior)
            directory = root / "runs" / rid
            trace = [
                json.loads(line)
                for line in (directory / "events.jsonl").read_text().splitlines()
            ]
            trials = [e["gauge_measurement"] for e in trace if "gauge_measurement" in e]
            refs = [(t, s) for t in trials for s in t["samples"]]
            self.assertEqual(len({s["operation_id"] for _, s in refs}), 12)
            self.assertEqual(len({s["sha256"] for _, s in refs}), 12)
            for t, s in refs:
                original = root / "maincam" / "frames" / s["frame_id"] / "sensor.raw"
                self.assertEqual(
                    hashlib.sha256(original.read_bytes()).hexdigest(), s["sha256"]
                )
                sidecar = json.loads(
                    (directory / "raw" / (s["frame_id"] + ".json")).read_text()
                )
                self.assertEqual(sidecar["stage_reference"]["custody"], t["custody"])
                self.assertEqual(
                    sidecar["objective_identity"]["barrel_id"], t["barrel"]["barrel_id"]
                )
            # Exact ID was on the stage earlier. Its observation no longer authorizes fresh measurement.
            with self.assertRaisesRegex(RuntimeError, "custody|closed clip"):
                await call(
                    client,
                    "measure_gauge",
                    run_id=rid,
                    key="obsolete",
                    reason="Check the old glass identity.",
                    identity_key=trials[0]["identity_key"],
                )
            self.assertEqual(len(plant.acquisitions), prior)
            # The independent CLI reconnects by run ID and completes using existing effects.
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "triAct.console.gauge_experiment",
                *MATERIAL[:2],
                "--url",
                origin,
                "--objectives",
                "40",
                "10",
                "--max-uncertainty-um",
                "1",
                "--run-id",
                rid,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            async with asyncio.timeout(35):
                stdout, stderr = await proc.communicate()
            self.assertEqual(proc.returncode, 0, stderr.decode())
            self.assertEqual(json.loads(stdout), result)
            self.assertEqual(len(plant.acquisitions), prior)
            fresh = await call(
                client,
                "open_session",
                backend="installed",
                cassette=True,
                goal="Inspect the earlier gauge comparison.",
            )
            later = await call(
                client,
                "recall_observations",
                run_id=fresh["id"],
                key="recall",
                topic="gauge.comparison",
                reason="Inspect both measured sources.",
            )
            self.assertEqual(len(later["observations"][0]["evidence"]), 2)
            self.assertTrue(
                all(
                    len(e["samples"]) == 3 for e in later["observations"][0]["evidence"]
                )
            )
            await call(
                client,
                "finish_session",
                run_id=fresh["id"],
                key="done",
                summary="Read the archived comparison.",
            )
            if dest := os.environ.get("TRIACT_GAUGE_REVIEW"):
                out = Path(dest)
                out.mkdir(parents=True, exist_ok=False)
                (out / "comparison.json").write_text(
                    json.dumps(result, indent=2) + "\n"
                )
                (out / "acquisition.json").write_text(
                    json.dumps(
                        dict(
                            rack_sha256=plant.physical["rack"].digest,
                            evidence="native fixture with independently generated camera images",
                            measurements=trials,
                            plant=plant.acquisitions,
                        ),
                        indent=2,
                    )
                    + "\n"
                )
                with ZipFile(out / "session.zip", "w", compression=ZIP_DEFLATED) as archive:
                    for file in sorted(directory.rglob("*")):
                        if file.is_file():
                            archive.write(file, file.relative_to(directory.parent))
                if browser := os.environ.get("TRIACT_GAUGE_VIEW"):
                    shutil.copytree(directory, Path(browser) / rid)

    @unittest.skipUnless(ClientSession, "optional MCP package")
    async def test_movement_of_glass_during_exposure_keeps_original_in_quarantine(self):
        from triAct.loader.endpoint import SENSOR

        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as st:
            root = Path(st.enter_context(tempfile.TemporaryDirectory()))
            plant = GlassPlant()
            _, hand, _, _, api, _ = await installed_label_fixture(
                st, root, configure_gauge=plant
            )
            rid = (
                await api.request(
                    "/api/runs",
                    dict(
                        source="agent",
                        backend="installed",
                        cassette=True,
                        goal="Check whether the reference remains seated.",
                    ),
                )
            )["run"]["id"]
            async with asyncio.TaskGroup() as group:
                group.create_task(hand(True, 1))
                group.create_task(
                    api.command(
                        rid,
                        "load",
                        "find_and_load_slide",
                        "Verify the first glass mark.",
                        slide_uid=MATERIAL[0],
                    )
                )
            contacts = root / "contacts"

            def disturb():
                bits = int(contacts.read_text())
                bits = (bits & ~(1 << SENSOR.index("stage_glass"))) | (
                    1 << SENSOR.index("stage_empty")
                )
                tmp = root / "stage-handoff.tmp"
                tmp.write_text(str(bits))
                tmp.replace(contacts)

            plant.after_pull = disturb
            with self.assertRaisesRegex((ValueError, RuntimeError), "quarantined"):
                await api.command(
                    rid,
                    "interrupted",
                    "measure_gauge",
                    "Measure while watching the independent stage contacts.",
                    identity_key="load",
                )
            quarantined = list((root / "runs" / rid / "quarantine").glob("*.json"))
            self.assertEqual(len(quarantined), 1)
            q = json.loads(quarantined[0].read_text())
            self.assertEqual(q["stage_before"]["custody"]["revision"], 1)
            self.assertEqual(q["state"]["status"], "quarantined")
            raw = (root / "maincam/frames" / q["frame_id"] / "sensor.raw").read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), q["pixel_sha256"])
            self.assertFalse(
                (root / "runs" / rid / "raw" / (q["frame_id"] + ".npy")).exists()
            )
            # The SDK emits a pre-capture freshness barrier plus one retained exposure.
            self.assertEqual([a["seq"] for a in plant.acquisitions], [1, 2])
            self.assertEqual(plant.acquisitions[-1]["sha256"], q["pixel_sha256"])
            self.assertEqual(
                len(list((root / "maincam/frames").glob("*/sensor.raw"))), 1
            )
            trace = (root / "runs" / rid / "events.jsonl").read_text()
            self.assertNotIn('"gauge_measurement":', trace)
            if dest := os.environ.get("TRIACT_GAUGE_FAULT"):
                Path(dest).write_text(json.dumps(q, indent=2) + "\n")


if __name__ == "__main__":
    unittest.main()
