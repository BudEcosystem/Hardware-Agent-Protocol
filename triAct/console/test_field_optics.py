"""Installed optics through native hub, loader, motor cores, separate barrel witness and MCP."""

import asyncio
import base64
from contextlib import AsyncExitStack
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image
from triAct.camera.endpoint import build_server
from triAct.camera.owner import CameraOwner
from triAct.camera.test_camera import Double
from triAct.firmware.gateway import Commission
from triAct.firmware.hub.__main__ import serve
from triAct.firmware.hub.fixture import native_fixture
from triAct.loader.client import HubLoader, Op
from triAct.loader.endpoint import LoaderCommission
from triAct.loader.test_contacts import ContactFixture
from .agent_stdio import LocalConsole
from .test_objective_registration import fixture_registration

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


class RuledField:
    """Independent optical plant. Input is emitted motor travel and camera acquisition sequence."""

    size = 160

    def __init__(self, rack):
        self.rack = rack
        y, x = np.indices((self.size, self.size))
        # One family of straight, alternating 10-photosite lands on the qualified ruled target.
        self.spectrum = np.fft.rfft2(np.where(x % 20 < 10, -1.0, 1.0))
        self.freq2 = (
            np.fft.fftfreq(self.size)[:, None] ** 2
            + np.fft.rfftfreq(self.size)[None, :] ** 2
        )
        self.radius2 = (
            (x + 0.5 - self.size / 2) ** 2 + (y + 0.5 - self.size / 2) ** 2
        ) / (self.size**2 / 2)
        self.records = {}
        self.flat = False
        self.shift_pixels = 0
        self.unseat = None

    def pulses(self, axis):
        return int.from_bytes(
            os.pread(self.rack.plants[axis].fileno(), 8, 0), "little", signed=True
        )

    def position(self):
        return self.pulses(7), self.pulses(9)

    def __call__(self, seq):
        iris, condenser = self.position()
        # The profile shared with the console contains no optical response or optimum.
        radial_error = abs(24 - condenser) / 24
        aperture_error = abs(20 - iris) / 20
        blur = 0.62 + 2.5 * aperture_error + 1.0 * radial_error
        pattern = np.fft.irfft2(
            self.spectrum * np.exp(-2 * np.pi**2 * blur**2 * self.freq2),
            s=(self.size, self.size),
        )
        if (iris, condenser) != (0, 0):
            pattern = np.roll(pattern, self.shift_pixels, axis=1)
        transmission = 1 - 0.23 * radial_error * self.radius2
        contrast = 1200 * (1 - 0.32 * radial_error) * (1 - 0.18 * aperture_error)
        counts = (2100 + pattern * contrast) * transmission
        if self.flat:
            counts = np.full_like(counts, 2100.0)
        signal = counts + np.random.default_rng(seq).normal(0, 1.8, counts.shape)
        raw = np.rint(signal).clip(0, 4095).astype("<u2").tobytes()
        sha = hashlib.sha256(raw).hexdigest()
        self.records[sha] = dict(
            sequence=seq,
            iris_pulses=iris,
            condenser_pulses=condenser,
            flat=self.flat,
            stationary_pulses={
                f"AX{i:02}": self.pulses(i) for i in (1, 2, 3, 4, 5, 6, 8)
            },
            supplied_port=int.from_bytes(
                os.pread(self.rack.rails.fileno(), 1, 0), "little"
            ),
        )
        if self.unseat is not None:
            self.unseat()
        return raw


async def installed_field(st, root, *, optical_plant=RuledField, instrument_options=None, camera_factory=Double, drive_loads=None, clutch_axes=(), load_slide=True, retained_plant=None, stage_navigation_setup=None, camera_timeout_s=1,
                          goal="Measure the ruled field at both iris marks and both condenser heights."):
    contacts = ContactFixture(root / "contacts", root / "outputs")
    if retained_plant is not None:
        retained_plant.power = False
        contacts.sensor.write_text(str(retained_plant.contacts()))
    rack = st.enter_context(
        native_fixture(loader_sensors=contacts.sensor, loader_actuators=contacts.output, drive_loads=drive_loads, retained_cassette=retained_plant is not None, stage_dock=stage_navigation_setup is not None,
                       **({"clutch_axes": clutch_axes} if clutch_axes else {}))
    )
    if retained_plant is not None:
        from triAct.loader.retained_plant import PlantPump
        def glass_power():
            port = os.pread(rack.rails.fileno(), 1, 0)
            return port == bytes([9]) and (rack.dock is None or rack.dock.read()[:2] == (3, 2))
        pump = st.enter_context(PlantPump(retained_plant, contacts.sensor, contacts.output, power=glass_power))
    axes, commissions = {}, []
    for number in range(1, 10):
        state = rack.connection.port(number).read()
        axis = f"AX{number:02}"
        commissions.append(
            Commission(
                axis,
                state.uid,
                state.boot,
                state.owner,
                state.encoder,
                state.invalid_edges,
                0,
                -100,
                100,
                1,
                drive_loads[number].period_ms if drive_loads and number in drive_loads else 2,
                85,
                **({"upstream_backlash_pulses":drive_loads[number].upstream_backlash_pulses,
                     "initial_flank_pulses":drive_loads[number].upstream_backlash_pulses//2}
                    if stage_navigation_setup and drive_loads and number in drive_loads else {}),
                **({"clutch_epoch": 0} if number in clutch_axes else {}),
            )
        )
        axes[axis] = dict(uid=state.uid, boot=state.boot)
        if number in clutch_axes:
            axes[axis]["clutch_required"] = True
    axes["AX05"]["settings"] = {"10": 0, "40": 40}
    axes["AX07"]["settings"] = {"42": 0, "68": 20}
    axes["AX08"]["settings"] = {"camera": 0, "ocular": 16}
    axes["AX09"]["settings"] = {"0": 0, "0.5": 24}
    boot = HubLoader(rack.connection, None).command(Op.READ).boot
    loader = LoaderCommission(
        "field cassette",
        "field registration",
        f"{boot:016x}",
        tuple(g.uid for g in retained_plant.glass) if retained_plant is not None else ("ruled-reference", "", "", "", "", ""),
        pickup_revision=int(retained_plant is not None),
    )
    field = optical_plant(rack)
    field.contact_fixture = contacts
    if retained_plant is not None:
        field.physical_cassette = pump
    navigation, options = None, {}
    if stage_navigation_setup:
        navigation, options = await stage_navigation_setup(st, root, field, axes, commissions, loader)
    hub = asyncio.create_task(
        serve(
            rack.connection,
            commissions,
            root / "state",
            root / "ports",
            simulated=True,
            loader_profile=loader,
            stage_navigation=navigation,
        )
    )

    async def stop_hub():
        hub.cancel()
        await asyncio.gather(hub, return_exceptions=True)

    st.push_async_callback(stop_hub)
    ports = root / "ports/ports.json"
    async with asyncio.timeout(12):
        while not ports.exists():
            if hub.done():
                await hub
            await asyncio.sleep(0.02)
    camera = camera_factory(size=(field.size, field.size), frame_source=field)
    owner = st.enter_context(
        CameraOwner(
            camera,
            camera.selected,
            root / "camera",
            lock_dir=root / "locks",
            timeout_s=camera_timeout_s,
        )
    )
    sensor = build_server(owner)
    st.push_async_callback(sensor.close)
    cam_addr = "unix:" + str(root / "camera.sock")
    listener = await sensor.listen(cam_addr)
    st.push_async_callback(listener.close)
    config = dict(
        format=1,
        name="Native dry field optics bench",
        fit_revision="field-native-" + rack.digest,
        test_fixture=True,
        ports=str(ports),
        axes=axes,
        camera_id=camera.selected,
        camera_serial=camera.serial,
        camera_output="camera",
        camera_endpoint=cam_addr,
        loader=dict(
            cassette_id=loader.cassette_id, registration_id=loader.registration_id
        ),
        field_optics=dict(
            qualification_id="ruled-field-native",
            slide_ids=["ruled-reference"],
            dry_objective=10,
            stationary_windows={f"AX{i:02}": [-5, 5] for i in range(1, 5)},
            iris_settings=["42", "68"],
            condenser_settings=["0", "0.5"],
            settle_ms=0,
        ),
    )
    reference = config["field_optics"]
    config["field_optics"] = [
        dict(reference, qualification_id="other-dry-objective", dry_objective=40),
        reference,
    ]
    seat, config["objective_reader"] = await fixture_registration(
        st, root, {**config, "ports": ports}, rack
    )
    config.update(options)
    if callable(instrument_options):
        config.update(await instrument_options(st, root, field, config))
    elif instrument_options:
        config.update(instrument_options)
    profile = root / "instrument.json"
    profile.write_text(json.dumps(config))
    console = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "triAct.console",
        "--port",
        "0",
        "--pace",
        "0",
        "--empty",
        "--instrument",
        str(profile),
        "--data",
        str(root / "runs"),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    async def stop_console():
        if console.returncode is None:
            console.terminate()
        await console.wait()

    st.push_async_callback(stop_console)
    line = (await asyncio.wait_for(console.stdout.readline(), 15)).decode()
    if "http://127.0.0.1:" not in line:
        if line.startswith("Traceback "):
            line += (await asyncio.wait_for(console.stdout.read(), 3)).decode()
        raise RuntimeError(line)
    origin = line.split()[-1]
    client = LocalConsole(origin)
    run = (
        await client.request(
            "/api/runs",
            dict(
                source="agent",
                backend="installed",
                cassette=True,
                goal=goal,
            ),
        )
    )["run"]
    rid = run["id"]
    if run["mode"] != "test_fixture":
        raise AssertionError(run)
    if retained_plant is not None:
        # One commissioning-key edge after the hub boot STOP. Travel contacts
        # come only from the six-body plant, including during slide handoffs.
        with pump.lock:
            retained_plant.reconcile = True
        async with asyncio.timeout(1):
            while not HubLoader(rack.connection, None).command(Op.READ).claim_ready:
                await asyncio.sleep(.01)
        with pump.lock:
            retained_plant.reconcile = False
    if not load_slide:
        return field, seat, client, rid, origin
    if retained_plant is not None:
        await client.command(rid, "load", "transfer", "Load the retained reference.",
                             direction="load", slide_id=loader.slots[0], slot_number=1,
                             expected_tick=0)
        return field, seat, client, rid, origin
    await contacts.key()
    async with asyncio.timeout(20):
        # A photographed distal reference may take several seconds before the
        # loader issues its first command. All subsequent contact deadlines remain local.
        start_timeout = 15 if "distal_reader" in config or stage_navigation_setup else 1.7
        handoff = asyncio.create_task(contacts.sensors_for_transfer(True, slot=1, start_timeout=start_timeout))
        try:
            await client.command(
                rid,
                "load",
                "transfer",
                "Load the commissioned ruled reference.",
                direction="load",
                slide_id="ruled-reference",
                slot_number=1,
                expected_tick=0,
            )
            await handoff
        finally:
            handoff.cancel()
            await asyncio.gather(handoff, return_exceptions=True)
    return field, seat, client, rid, origin


class FieldSelectionRules(unittest.IsolatedAsyncioTestCase):
    async def test_ambiguous_scope_no_match_or_duplicate_id_never_starts_motion(self):
        from . import field_optics as f

        axes = {f"AX{i:02}": {} for i in range(1, 10)}
        axes["AX05"]["settings"] = {"10": 0, "40": 40}
        axes["AX08"]["settings"] = {"camera": 0}
        axes["AX07"]["settings"] = {"42": 0, "68": 20}
        axes["AX09"]["settings"] = {"0": 0, "0.5": 24}
        base = dict(
            qualification_id="ruling-A",
            slide_ids=["ruler"],
            dry_objective=10,
            stationary_windows={k: [-2, 2] for k in f.STATIONARY},
            iris_settings=["42", "68"],
            condenser_settings=["0", "0.5"],
            settle_ms=0,
        )
        scope = dict(
            custody={"stage": "ruler"},
            objective="10",
            spindles={k: {"absolute_pulses": 2} for k in f.STATIONARY},
        )
        duplicate = deepcopy(base)
        with self.assertRaisesRegex(ValueError, "distinct qualification"):
            f.profiles([base, duplicate], axes)
        overlap = dict(base, qualification_id="ruling-B")
        configs = [base, overlap]

        async def refuse(current):
            # Exercise the real profile selector. Motion and camera acquisition must remain untouched.
            job = SimpleNamespace(
                device=SimpleNamespace(
                    conf={"field_optics": configs},
                    axes=axes,
                    held_homing_leases=lambda **_: AsyncExitStack(),
                ),
                guard=AsyncMock(),
            )
            with (
                patch.object(f, "stage_scope", new=AsyncMock(return_value=current)),
                patch.object(f, "FieldScan") as scan,
            ):
                with self.assertRaisesRegex(ValueError, "unique qualified"):
                    await f.tune_field(job, "refused")
                scan.assert_not_called()

        self.assertTrue(
            all(f.matches_field(c, scope) for c, _ in f.profiles(configs, axes))
        )
        await refuse(scope)
        for section, change in [
            ("custody", {"stage": "other"}),
            ("objective", "40"),
            ("spindles", {**scope["spindles"], "AX03": {"absolute_pulses": 3}}),
        ]:
            altered = {**scope, section: change}
            self.assertFalse(f.matches_field(base, altered))
            await refuse(altered)

    def test_rank_requires_separate_competitors_and_disjoint_repeat_allowances(self):
        from .field_optics import ranked_positions

        def position(iris, cond, score, accepted=True):
            return dict(
                iris_setting=iris,
                condenser_setting=cond,
                assessment=dict(score=score, uncertainty=0.02, accepted=accepted),
            )

        best = position("open", "upper", 0.5)
        iris = position("closed", "upper", 0.30)
        cond = position("open", "lower", 0.40)
        diagonal = position("closed", "lower", 0.25)
        self.assertIs(ranked_positions([diagonal, iris, cond, best])[0], best)
        for unpaired in (
            [best, diagonal],
            [best, iris, diagonal],
            [best, cond, diagonal],
            [best, iris, diagonal, position("open", "lower", 0.40, False)],
        ):
            self.assertIn("each control", ranked_positions(unpaired)[1])
        for other in (0.46, 0.47, 0.5):
            self.assertIn(
                "overlaps",
                ranked_positions([best, iris, position("open", "lower", other)])[1],
            )
        self.assertIsNone(ranked_positions([position("open", "upper", 0.5, False)])[0])


class NativeFieldTuning(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(
        ClientSession, "Install the optional MCP client for external stdio coverage."
    )
    async def test_coupled_response_flat_field_and_seat_loss(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            field, seat, client, rid, origin = await installed_field(stack, root)
            log = stack.enter_context(open(os.devnull, "w"))
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "triAct.console.agent_stdio", "--url", origin],
            )
            streams = await stack.enter_async_context(stdio_client(params, errlog=log))
            session = await stack.enter_async_context(ClientSession(*streams))
            await session.initialize()

            async def tune(key):
                return await session.call_tool(
                    "tune_field_optics",
                    dict(
                        run_id=rid,
                        key=key,
                        reason="Compare this registered target across the commissioned dry field settings.",
                    ),
                )

            self.assertEqual(field.position(), (0, 0))
            success = await tune("measure")
            self.assertFalse(success.isError, str(success.content[:1])[:1800])
            response = success.structuredContent["result"]
            receipt = response["field_optics"]
            self.assertEqual(receipt["status"], "confirmed", receipt)
            self.assertEqual(field.position(), (20, 24))
            self.assertEqual(
                {
                    (p["iris_setting"], p["condenser_setting"])
                    for p in receipt["positions"]
                },
                {("42", "0"), ("42", "0.5"), ("68", "0"), ("68", "0.5")},
            )
            samples = receipt["samples"]
            self.assertEqual(receipt["evidence"], "fixture")
            self.assertEqual(
                (
                    receipt["selected"]["iris_setting"],
                    receipt["selected"]["condenser_setting"],
                ),
                ("68", "0.5"),
            )
            self.assertEqual(len(samples), 10)
            self.assertTrue(
                all(
                    m["pod_axis"] in ("AX07", "AX09")
                    and m["result"]["vm_off_mv"] < 1000
                    for m in receipt["moves"]
                )
            )
            self.assertEqual(len({s["frame_id"] for s in samples}), len(samples))
            self.assertEqual(len({s["frame"] for s in samples}), len(samples))
            acquisitions = []
            for sample in samples:
                frame = sample["frame_id"]
                metadata = json.loads(
                    (root / "runs" / rid / "raw" / (frame + ".json")).read_text()
                )
                raw = (root / "camera/frames" / frame / "sensor.raw").read_bytes()
                sha = hashlib.sha256(raw).hexdigest()
                self.assertEqual(metadata["sha256"], sha)
                self.assertEqual(
                    metadata["objective_identity"]["barrel_id"], "Barrel-10-A"
                )
                native = field.records[sha]
                self.assertEqual(
                    (native["iris_pulses"], native["condenser_pulses"]),
                    (sample["iris_pulses"], sample["condenser_pulses"]),
                )
                self.assertEqual(set(native["stationary_pulses"].values()), {0})
                self.assertEqual(native["supplied_port"], 0)
                self.assertEqual(sample["sha256"], sha)
                np.testing.assert_array_equal(
                    np.load(
                        root / "runs" / rid / sample["raw_frame"], allow_pickle=False
                    ).ravel(),
                    np.frombuffer(raw, dtype="<u2"),
                )
                acquisitions.append(dict(frame_id=frame, sha256=sha, **native))
            self.assertEqual(len({a["sequence"] for a in acquisitions}), len(samples))
            for x in acquisitions[-2:]:
                self.assertEqual((x["iris_pulses"], x["condenser_pulses"]), (20, 24))
            image = next(v for v in success.content if v.type == "image")
            preview = Image.open(BytesIO(base64.b64decode(image.data)))
            self.assertEqual(preview.size, (field.size, field.size))
            self.assertEqual(
                base64.b64decode(image.data),
                (root / "runs" / rid / samples[-1]["frame"]).read_bytes(),
            )
            self.assertTrue(
                all(
                    p["assessment"]["minimum_field_correlation"] >= 0.90
                    for p in receipt["positions"]
                )
            )
            self.assertTrue(
                all("target_fingerprint" not in s["quality"] for s in samples)
            )
            count = len(field.records)
            replay = await tune("measure")
            self.assertFalse(replay.isError)
            self.assertEqual(
                replay.structuredContent["result"]["field_optics"], receipt
            )
            self.assertEqual(len(field.records), count)

            confirmed_run = rid
            await client.command(
                rid,
                "finish-confirmed",
                "finish",
                "Confirmed the optics on the registered ruled field.",
            )
            async with asyncio.timeout(6):
                while True:
                    listed = (await client.request("/api/runs"))["runs"]
                    if (
                        next(r for r in listed if r["id"] == rid)["status"]
                        == "complete"
                    ):
                        break
                    await asyncio.sleep(0.04)
            if view_dir := os.environ.get("TRIACT_FIELD_OPTICS_VIEW"):
                shutil.copytree(root / "runs" / rid, Path(view_dir) / rid)
            rid = (
                await client.request(
                    "/api/runs",
                    dict(
                        source="agent",
                        backend="installed",
                        cassette=True,
                        goal="Check refusal for blank glass and a lost barrel seat.",
                    ),
                )
            )["run"]["id"]
            memory = (
                await client.command(
                    rid,
                    "recall",
                    "recall",
                    "Review the confirmed field for this instrument.",
                    topic="optics.target",
                )
            )["observations"]
            self.assertEqual(
                memory[0]["evidence"][0]["samples"][-1]["sha256"], samples[-1]["sha256"]
            )
            self.assertEqual(len(memory), 1)
            # Start the flat case on two independently registered, nonwinning spindle origins.
            await client.command(
                rid,
                "park-iris",
                "optic",
                "Reinsert the first iris mark.",
                control="iris_pct",
                value=42,
            )
            await client.command(
                rid,
                "park-height",
                "optic",
                "Reinsert the first height mark.",
                control="condenser_mm",
                value=0,
            )
            self.assertEqual(field.position(), (0, 0))
            field.flat = True
            absent = await tune("flat")
            self.assertFalse(absent.isError, str(absent.content[:1])[:1600])
            flat = absent.structuredContent["result"]["field_optics"]
            self.assertEqual(flat["status"], "inconclusive")
            self.assertNotIn("selected", flat)
            self.assertEqual(flat["final"], flat["initial"])
            self.assertTrue(
                all(not p["assessment"]["accepted"] for p in flat["positions"])
            )
            self.assertEqual(
                [sample["phase"] for sample in flat["samples"][-2:]],
                ["restoration", "restoration"],
            )
            self.assertEqual(field.position(), (0, 0))
            self.assertTrue(
                all(
                    field.records[
                        hashlib.sha256(
                            (
                                root / "camera/frames" / s["frame_id"] / "sensor.raw"
                            ).read_bytes()
                        ).hexdigest()
                    ]["flat"]
                    for s in flat["samples"]
                )
            )

            field.flat = False
            field_shift = 7
            field.shift_pixels = field_shift
            shifted = await tune("shift-field")
            self.assertTrue(shifted.isError)
            self.assertIn("target structure changed", str(shifted.content))
            self.assertEqual(field.position(), (0, 24))
            self.assertIsNone(seat.fault)
            async with asyncio.timeout(6):
                while next(
                    r
                    for r in (await client.request("/api/runs"))["runs"]
                    if r["id"] == rid
                )["status"] in ("running", "queued"):
                    await asyncio.sleep(0.04)
            drift_events = [
                json.loads(line)
                for line in (root / "runs" / rid / "events.jsonl")
                .read_text()
                .splitlines()
            ]
            drift = next(
                row["field_optics_interruption"]
                for row in drift_events
                if "field_optics_interruption" in row
            )
            self.assertEqual((drift["completed_moves"], drift["exposures"]), (1, 4))
            self.assertEqual(os.pread(field.rack.rails.fileno(), 1, 0), b"\0")
            shift_samples = [
                row["field_optics_sample"]
                for row in drift_events
                if "field_optics_sample" in row
            ][-4:]
            self.assertEqual(len(shift_samples), 4)
            self.assertEqual(
                [row["condenser_pulses"] for row in shift_samples], [0, 0, 24, 24]
            )
            self.assertTrue(all(row["quality"]["accepted"] for row in shift_samples))
            shift_run = rid
            field.shift_pixels = 0
            rid = (
                await client.request(
                    "/api/runs",
                    dict(
                        source="agent",
                        backend="installed",
                        cassette=True,
                        goal="Check optical-seat departure during the field scan.",
                    ),
                )
            )["run"]["id"]
            await client.command(
                rid,
                "reinspect-height",
                "optic",
                "Reestablish the inspected initial height.",
                control="condenser_mm",
                value=0,
            )

            def unseat_after_departure():
                if field.position() != (0, 0):
                    seat.fault = "unseated"

            field.unseat = unseat_after_departure
            interrupted = await tune("unseat")
            self.assertTrue(interrupted.isError)
            self.assertEqual(seat.fault, "unseated")
            stop_pose = field.position()
            self.assertNotEqual(stop_pose, (0, 0))
            await asyncio.sleep(0.15)
            self.assertEqual(field.position(), stop_pose)
            self.assertEqual(os.pread(field.rack.rails.fileno(), 1, 0), b"\0")
            rejected = list((root / "runs" / rid / "quarantine").glob("*.json"))
            self.assertEqual(len(rejected), 1)
            quarantined = json.loads(rejected[0].read_text())
            self.assertEqual(quarantined["state"]["status"], "quarantined")
            self.assertEqual(
                hashlib.sha256(
                    (
                        root / "camera/frames" / quarantined["frame_id"] / "sensor.raw"
                    ).read_bytes()
                ).hexdigest(),
                quarantined["pixel_sha256"],
            )
            events = [
                json.loads(line)
                for line in (root / "runs" / rid / "events.jsonl")
                .read_text()
                .splitlines()
            ]
            interrupt = next(
                event["field_optics_interruption"]
                for event in events
                if "field_optics_interruption" in event
            )
            self.assertGreater(interrupt["completed_moves"], 0)
            self.assertEqual(interrupt["exposures"], 2)
            if dest := os.environ.get("TRIACT_FIELD_OPTICS_REVIEW"):
                out = Path(dest)
                out.mkdir(parents=True, exist_ok=False)
                (out / "confirmed.json").write_text(
                    json.dumps(receipt, indent=2) + "\n"
                )
                (out / "inconclusive.json").write_text(
                    json.dumps(flat, indent=2) + "\n"
                )
                (out / "native-witnesses.json").write_text(
                    json.dumps(
                        dict(
                            evidence="native integration fixture",
                            confirmed_run=confirmed_run,
                            shift_run=shift_run,
                            target_shift_interruption=drift,
                            target_shift_native_photosites=field_shift,
                            target_shift_samples=[
                                {
                                    k: s[k]
                                    for k in (
                                        "frame_id",
                                        "iris_pulses",
                                        "condenser_pulses",
                                        "operation_id",
                                        "sha256",
                                    )
                                }
                                for s in shift_samples
                            ],
                            fault_run=rid,
                            interruption=interrupt,
                            native_firmware_sha256=field.rack.digest,
                            acquisition=acquisitions,
                            interrupted_pose_pulses=list(stop_pose),
                            hub_selection_after_interrupt=0,
                            quarantine=json.loads(rejected[0].read_text()),
                        ),
                        indent=2,
                    )
                    + "\n"
                )
                (out / "returned-preview.png").write_bytes(base64.b64decode(image.data))
                for name, s in [
                    ("shift-reference", shift_samples[0]),
                    ("shifted", shift_samples[-1]),
                ]:
                    data = (
                        root / "camera/frames" / s["frame_id"] / "sensor.raw"
                    ).read_bytes()
                    self.assertEqual(hashlib.sha256(data).hexdigest(), s["sha256"])
                    (out / (name + ".raw")).write_bytes(data)
                (out / "quarantined.raw").write_bytes(
                    (
                        root / "camera/frames" / quarantined["frame_id"] / "sensor.raw"
                    ).read_bytes()
                )
                for i, idx in [("initial", 0), ("selected", -1)]:
                    (out / (i + ".raw")).write_bytes(
                        (
                            root
                            / "camera/frames"
                            / acquisitions[idx]["frame_id"]
                            / "sensor.raw"
                        ).read_bytes()
                    )
