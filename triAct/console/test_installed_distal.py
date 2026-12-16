"""Fresh downstream AX07/AX08 reads through the installed console, real gateway and PTYs."""

import asyncio
from contextlib import AsyncExitStack
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

from triAct.distal_reader.endpoint import build_server
from triAct.distal_reader.reader import Reader
from .test_field_optics import installed_field, RuledField


def registration_for_bench(
    root, rack, endpoint, sample_directory, reader_uid, calibration_id, mount_ids
):
    """The small lab fixture's own linear scales. AX08 has negative motor-to-mm sign."""
    iris, beam = rack.connection.port(7).read(), rack.connection.port(8).read()
    record = dict(
        format=1,
        qualification_id="synthetic-installed-distal-metrology-1",
        fit_revision="field-native-" + rack.digest,
        reader_uid=reader_uid,
        calibration_id=calibration_id,
        source="fixture",
        expires_utc=time.time() + 3600,
        max_sample_age_ms=1500,
        controls={
            "iris_pct": dict(
                axis="AX07",
                unit="deg",
                mount_id=mount_ids["iris_pct"],
                pod_uid=iris.uid,
                pod_boot=iris.boot,
                hard_range=[8, 22],
                motor_window=[0, 20],
                motor_sign=1,
                max_step=0.51,
                overshoot=0.005,
                edge_uncertainty=0.003,
                max_uncertainty=0.05,
                progress_window_pulses=4,
                minimum_journey_edges=1,
                marks={
                    "42": dict(band=[9.6, 10.4], landing_pulses=[0, 0]),
                    "68": dict(band=[19.6, 20.4], landing_pulses=[20, 20]),
                },
                percent_curve=[[9, 39.4], [10, 42], [20, 68], [21, 70.6]],
            ),
            "beam_path": dict(
                axis="AX08",
                unit="mm",
                mount_id=mount_ids["beam_path"],
                pod_uid=beam.uid,
                pod_boot=beam.boot,
                hard_range=[-0.6, 3.8],
                motor_window=[0, 16],
                motor_sign=-1,
                max_step=0.202,
                overshoot=0.002,
                edge_uncertainty=0.002,
                max_uncertainty=0.025,
                progress_window_pulses=4,
                minimum_journey_edges=1,
                marks={
                    "camera": dict(band=[3.02, 3.38], landing_pulses=[0, 0]),
                    "ocular": dict(band=[-0.18, 0.18], landing_pulses=[16, 16]),
                },
            ),
        },
    )
    for c in record["controls"].values():
        c["gateway_datum"] = dict(
            datum_pulses=0,
            datum_encoder_edges=0,
            encoder_sign=1,
            upstream_backlash_pulses=0,
            initial_flank_pulses=0,
            period_ms=2,
            datum_phase_index=0,
        )
    path = Path(root) / "distal-qualification.json"
    path.write_text(json.dumps(record, indent=2) + "\n")
    return {
        "distal_reader": dict(
            endpoint=endpoint,
            registration=str(path),
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            sample_directory=str(sample_directory),
        )
    }


class Acquisition:
    source = "fixture"
    uid = "native-distal-dial-QA"
    calibration_id = "measured-lab-stand-coordinates-R1"

    def __init__(self):
        self.rack = None
        self.mode = None

    def mount_id(self, control):
        return {"iris_pct": "iris-lab-fiducial", "beam_path": "selector-lab-fiducial"}[
            control
        ]

    def sample(self, control, started):
        axis = 7 if control == "iris_pct" else 8
        # Read only the independently applied shaft, never the upstream command.
        p = int.from_bytes(
            os.pread(self.rack.plants[axis].fileno(), 8, 0), "little", signed=True
        )
        x = 10 + 0.5 * p if axis == 7 else 3.2 - 0.2 * p
        if self.mode == "changed_phase" and axis == 8:
            x += 0.045
        if self.mode == "soft_miss" and axis == 8 and p == 16:
            x = 0.14
        if self.mode == "detached" and axis == 8:
            x = 3.2
        if self.mode == "occluded":
            raise ValueError("Target is occluded.")
        if self.mode == "unseated" and axis == 8:
            x = 1.3
        return dict(
            position=x,
            uncertainty=0.002,
            details=dict(dial_mm_or_deg=x),
            originals={"independent-dial.txt": str(x).encode()},
        )


class InstalledDistalTests(unittest.IsolatedAsyncioTestCase):
    async def bench(self, stack, root):
        acquisition = Acquisition()
        endpoint = "unix:" + str(root / "distal.sock")
        path = root / "reader-samples"
        reader = Reader(acquisition, path)
        acquisition.reader = reader
        service = build_server(reader, root / "reader-service")
        stack.push_async_callback(service.close)
        listener = await service.listen(endpoint)
        stack.push_async_callback(listener.close)
        options = {}

        def factory(rack):
            acquisition.rack = rack
            options.update(
                registration_for_bench(
                    root,
                    rack,
                    endpoint,
                    path,
                    reader.uid,
                    acquisition.calibration_id,
                    {k: acquisition.mount_id(k) for k in ("iris_pct", "beam_path")},
                )
            )
            acquisition.field = RuledField(rack)
            return acquisition.field

        field, seat, api, rid, origin = await installed_field(
            stack, root, optical_plant=factory, instrument_options=options
        )
        return acquisition, api, rid

    async def test_installed_normal_and_refusals(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            sensor, api, rid = await self.bench(stack, root)

            async def cmd(key, action, **args):
                return await api.command(
                    rid, key, action, "Exercise fitted distal optical feedback.", **args
                )

            raw = await cmd("first", "capture")
            moves = []
            for key, control, value in (
                ("iris", "iris_pct", 68),
                ("ocular", "beam_path", "ocular"),
                ("camera", "beam_path", "camera"),
            ):
                ans = await cmd(key, "optic", control=control, value=value)
                op = ans["operation"]
                self.assertEqual(op["distal_witness"]["registered_setting"], str(value))
                self.assertEqual(op["effect"], "unverified")
                self.assertTrue(
                    all(
                        s["motion"]["result"]["vm_off_mv"] == 0
                        for s in op["released_steps"]
                    )
                )
                moves.append(op)
            returned = await cmd("return", "capture")
            self.assertNotEqual(raw["frame_id"], returned["frame_id"])
            self.assertEqual(
                returned["distal_reference"]["after"]["beam_path"][
                    "registered_setting"
                ],
                "camera",
            )
            for op in moves:
                steps = op["released_steps"]
                seq = [o["after"]["sequence"] for o in steps]
                self.assertEqual(seq, sorted(set(seq)))
            sensor.mode = "detached"
            with self.assertRaises(Exception) as stuck:
                await cmd("detach", "optic", control="beam_path", value="ocular")
            self.assertIn("progress", str(stuck.exception))
            with self.assertRaises(Exception) as blocked:
                await cmd("repeat", "optic", control="beam_path", value="camera")
            self.assertIn("quarantin", str(blocked.exception).lower())
            with self.assertRaises(Exception):
                await cmd("noimage", "capture")
            state = sensor.rack.connection.port(8).read()
            self.assertFalse(state.permit)
            self.assertEqual(state.vm_mv, 0)
            if out := os.environ.get("TRIACT_INSTALLED_DISTAL_CHECKOUT"):
                out = Path(out)
                out.mkdir(parents=True, exist_ok=True)

                def sample_hashes(tree):
                    if isinstance(tree, dict):
                        if "sample_sha256" in tree:
                            yield tree["sample_sha256"]
                        for val in tree.values():
                            yield from sample_hashes(val)
                    if isinstance(tree, list):
                        for val in tree:
                            yield from sample_hashes(val)

                archive = out / "evidence.zip"
                with ZipFile(archive, "w", compression=ZIP_DEFLATED) as proof:
                    for h in sorted(set(sample_hashes([raw, returned, moves]))):
                        source = root / "reader-samples" / (h + ".zip")
                        assert hashlib.sha256(source.read_bytes()).hexdigest() == h
                        proof.write(source, "samples/" + source.name)
                    for capture in (raw, returned):
                        frame = capture["frame_id"]
                        for name in ("sensor.raw", "frame.json"):
                            proof.write(
                                root / "camera" / "frames" / frame / name,
                                "camera/" + frame + "/" + name,
                            )
                (out / "receipt.json").write_text(
                    json.dumps(
                        dict(
                            run=rid,
                            source="installed HTTP console, compiled nine-axis gateway, independent synthetic dial and camera SDK fixture",
                            archive_sha256=hashlib.sha256(
                                archive.read_bytes()
                            ).hexdigest(),
                            moves=moves,
                            frames=[raw, returned],
                            fault=str(stuck.exception),
                            failed_axis_vm_mv=state.vm_mv,
                        ),
                        indent=2,
                    )
                    + "\n"
                )
                (out / "registration-example.json").write_bytes(
                    (root / "distal-qualification.json").read_bytes()
                )

    async def test_capture_quarantine_and_ambiguous_source(self):
        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            sensor, api, rid = await self.bench(stack, root)
            first = await api.command(
                rid, "stable", "capture", "Confirm the independent initial geometry."
            )
            sensor.field.unseat = lambda: setattr(sensor, "mode", "unseated")
            with self.assertRaisesRegex(Exception, "quarantined"):
                await api.command(
                    rid,
                    "change",
                    "capture",
                    "Challenge the distal selector during camera integration.",
                )
            artifacts = list(root.rglob("quarantine/*.json"))
            self.assertTrue(artifacts)
            rejected = json.loads(artifacts[-1].read_text())
            self.assertNotEqual(first["frame_id"], rejected["frame_id"])
            self.assertIn("before", rejected)
            self.assertIn("pixel_sha256", rejected)
            self.assertTrue(rejected["camera_operation_id"])
            self.assertFalse(
                any(
                    (p / (rejected["frame_id"] + ".npy")).exists()
                    for p in root.rglob("raw")
                )
            )
            with self.assertRaisesRegex(Exception, "registered motor landing"):
                await api.command(
                    rid,
                    "ambiguous",
                    "optic",
                    "Avoid driving from an ambiguous transfer position.",
                    control="beam_path",
                    value="ocular",
                )
            axis = sensor.rack.connection.port(8).read()
            self.assertEqual((axis.encoder, axis.vm_mv), (0, 0))
            if out := os.environ.get("TRIACT_INSTALLED_DISTAL_CHECKOUT"):
                (Path(out) / "quarantine.json").write_text(
                    json.dumps(rejected, indent=2) + "\n"
                )

    async def test_identity_freshness_archive_and_provenance(self):
        from unittest.mock import patch

        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            sensor, api, rid = await self.bench(stack, root)
            await api.command(
                rid, "ready", "read", "Read the initially registered distal sensors."
            )
            original = sensor.reader.measure
            for i, override in enumerate(
                (
                    {"source": "hardware"},
                    {"mount_id": "another bracket"},
                    {"challenge": "f" * 32},
                    {"service_epoch": "old epoch"},
                    {"sequence": 1},
                    {"started_monotonic_ns": 1},
                    {"uncertainty": 1.0},
                    {"sample_sha256": "0" * 64},
                )
            ):
                with self.subTest(override=override):

                    def broken(control, nonce):
                        return {**original(control, nonce), **override}

                    with (
                        patch.object(sensor.reader, "measure", broken),
                        self.assertRaises(Exception),
                    ):
                        await api.command(
                            rid,
                            "reject" + str(i),
                            "optic",
                            "Reject an invalid independent distal witness.",
                            control="beam_path",
                            value="ocular",
                        )
                    actual = sensor.rack.connection.port(8).read()
                    self.assertEqual((actual.encoder, actual.vm_mv), (0, 0))
            config = json.loads((root / "instrument.json").read_text())
            config["test_fixture"] = False
            from .installed_distal import load_config

            config["camera_output"] = root / "camera"
            with self.assertRaisesRegex(ValueError, "source"):
                load_config(config, root)
            config["test_fixture"] = True
            config["distal_reader"]["sha256"] = "d" * 64
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                load_config(config, root)

    async def test_measured_bidirectional_phase(self):
        from .distal_landings import write_landing_survey
        from .installed import read_config, installed_instrument

        asyncio.get_running_loop().set_debug(False)
        async with AsyncExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            sensor, api, rid = await self.bench(stack, root)
            journeys = []
            for i, target in enumerate(("ocular", "camera", "ocular", "camera")):
                r = await api.command(
                    rid,
                    f"enrol{i}",
                    "optic",
                    "Survey the released directional landings.",
                    control="beam_path",
                    value=target,
                )
                journeys.append(r["operation"])
            await api.command(
                rid,
                "finish-enrolment",
                "finish",
                "Release the instrument after four commissioned traversals.",
            )
            async with asyncio.timeout(10):
                while (await api.request(api.path(rid) + "/events"))["run"][
                    "status"
                ] == "running":
                    await asyncio.sleep(0.025)
            config = root / "instrument.json"
            env = json.loads(config.read_text())
            file = Path(env["distal_reader"]["registration"])
            record = json.loads(file.read_text())
            c = record["controls"]["beam_path"]
            c["marks"]["ocular"]["band"] = [-0.13, 0.13]
            c["marks"]["camera"]["band"] = [3.07, 3.33]

            def commit():
                raw = (json.dumps(record, indent=2) + "\n").encode()
                file.write_bytes(raw)
                env["distal_reader"]["sha256"] = hashlib.sha256(raw).hexdigest()
                config.write_text(json.dumps(env))

            commit()
            with self.assertRaisesRegex(ValueError, "single-step clearance"):
                read_config(config)
            c["landing_mode"] = "measured_landings"
            c["phase_repeatability"] = 0.008
            c["landing_survey"] = write_landing_survey(
                root / "landings.json", "beam_path", journeys
            )
            commit()
            profile = read_config(config)
            async with installed_instrument(profile, lambda: False) as dev:
                sensor.mode = "changed_phase"
                with self.assertRaisesRegex(ValueError, "registered motor landing"):
                    await dev.set_optic("beam_path", "ocular")
                self.assertEqual(sensor.rack.connection.port(8).read().encoder, 0)
                sensor.mode = None
                outward = await dev.set_optic("beam_path", "ocular")
                self.assertEqual(
                    outward["distal_witness"]["registered_setting"], "ocular"
                )
                home = await dev.set_optic("beam_path", "camera")
                self.assertEqual(home["distal_witness"]["registered_setting"], "camera")
                sensor.mode = "soft_miss"
                with self.assertRaisesRegex(ValueError, "phase envelope") as refused:
                    await dev.set_optic("beam_path", "ocular")
                state = await dev.axis_state("AX08")
                self.assertEqual((state["absolute_pulses"], state["vm_mv"]), (16, 0))
                with self.assertRaisesRegex(ValueError, "quarantined"):
                    await dev.set_optic("beam_path", "camera")
                if out := os.environ.get("TRIACT_INSTALLED_DISTAL_CHECKOUT"):
                    out = Path(out)
                    out.mkdir(parents=True, exist_ok=True)
                    proof = out / "measured-phase.zip"
                    with ZipFile(proof, "w", compression=ZIP_DEFLATED) as package:
                        package.write(file, "registration.json")
                        package.write(root / "landings.json", "landings.json")
                        for sample in (root / "reader-samples").glob("*.zip"):
                            package.write(sample, "samples/" + sample.name)
                    (out / "measured-phase.json").write_text(
                        json.dumps(
                            dict(
                                scope="independently enrolled synthetic fixture phases; narrower 0.26 mm seats fail the universal 0.308 mm bound",
                                enrolment_legs=4,
                                profile_sha256=profile["distal_reader"]["digest"],
                                survey_sha256=c["landing_survey"]["sha256"],
                                archive_sha256=hashlib.sha256(
                                    proof.read_bytes()
                                ).hexdigest(),
                                outbound=outward,
                                returned=home,
                                miss=str(refused.exception),
                                miss_position=state["absolute_pulses"],
                                miss_vm_mv=state["vm_mv"],
                            ),
                            indent=2,
                        )
                        + "\n"
                    )
            c["landing_survey"] = write_landing_survey(
                root / "oneside.json", "beam_path", journeys[:1]
            )
            commit()
            with self.assertRaisesRegex(ValueError, "two independent"):
                read_config(config)
