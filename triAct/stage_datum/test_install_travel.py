"""Run actual offline CLI qualification/install and reject a substituted rotary commission."""

from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess, sys, tempfile, unittest
from triAct.firmware.gateway import Commission
from triAct.firmware.stage_navigation import bindings, StageNavigation
from triAct.loader.endpoint import LoaderCommission
from triAct.rotor_reader.fixture import fixture_profile
from .reader import sha, canonical
from .travel import fixture_receipt, receipt_digest


class Installation(unittest.TestCase):
    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            survey = root / "records"
            survey.mkdir()
            data = root / "installed"
            data.mkdir()

            def save(path, value):
                path.write_bytes(canonical(value))
                return path

            def invoke(*args, ok=True):
                run = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "triAct.stage_datum.install_travel",
                        *map(str, args),
                    ],
                    capture_output=True,
                    text=True,
                )
                if ok:
                    self.assertEqual(run.returncode, 0, run.stderr)
                    return json.loads(run.stdout)
                self.assertNotEqual(run.returncode, 0)
                return run.stderr

            stage = dict(
                reader_uid="fixture-camera",
                mount_id="registered-fixture-stage",
                calibration_id=sha(b"camera"),
                samples="stage/samples",
                endpoint="unix:/stage/fixture",
            )
            r = {}
            axes = {}
            rotors = {}
            files = {}
            for i in (3, 4):
                a = f"AX{i:02}"
                uid = f"{i:024x}"
                c = Commission(
                    a, uid, i + 10, 0, 0, 0, 0, -100, 100, 1, 4, 40, clutch_epoch=0
                )
                r[a] = c
                files[a] = save(root / (a + ".json"), asdict(c))
                axes[a] = dict(uid=uid, boot=c.boot, clutch_required=True)
                cal = fixture_profile(a, uid)
                rotors[a] = dict(
                    reader_uid=cal.reader_uid,
                    mount_id=cal.mount_id,
                    calibration_id=cal.calibration_id,
                    head_uid=cal.head_uid,
                    reader_boot=f"{i:016x}",
                    calibration_digest=cal.digest,
                    calibration=asdict(cal),
                    endpoint="unix:/rotor/" + a,
                )
            m = dict(stage=stage, rotors=rotors)
            loader = LoaderCommission(
                "cassette-01",
                "fixture-registration",
                "0000000000000021",
                ("s1", "s2", "s3", "s4", "s5", "s6"),
            )
            l = save(data / "loader.json", asdict(loader))
            cfg = save(
                data / "instrument.json",
                dict(
                    format=1,
                    test_fixture=True,
                    ports="ports",
                    camera_output="camera",
                    camera_endpoint="unix:/specimen",
                    camera_id="camera",
                    camera_serial="fixture-camera-sensor",
                    axes=axes,
                    loader=dict(
                        registration_id=loader.registration_id,
                        cassette_id=loader.cassette_id,
                    ),
                    stage_metrology=m,
                ),
            )
            ids = bindings(m, r, loader, "qualified-scope")
            fixture = fixture_receipt(ids)
            registration = save(root / "registration.json", fixture["registration"])
            for n, row in enumerate(fixture["records"]):
                save(survey / f"{n:03}.json", row)
            receipt = root / "travel-receipt.json"
            q = invoke("qualify", registration, survey, "--out", receipt)
            self.assertEqual(q["receipt_sha256"], receipt_digest(fixture))
            self.assertEqual(q["qualified_cases"], 216)
            flags = [
                "install",
                cfg,
                "--profile",
                files["AX03"],
                "--profile",
                files["AX04"],
                "--loader-profile",
                l,
                "--receipt",
                receipt,
                "--receipt-sha256",
                q["receipt_sha256"],
                "--clearance-id",
                "qualified-scope",
            ]
            result = root / "gateway-stage.json"
            approved = invoke(*flags, "--simulated", "--out", result)
            self.assertEqual(approved["stage_travel_sha256"], q["receipt_sha256"])
            loaded = json.loads(result.read_text())
            self.assertEqual(
                loaded["stage_metrology"]["stage"]["samples"],
                str(data / "stage/samples"),
            )
            nav = StageNavigation(
                loaded, list(r.values()), loader, root / "gateway-state", simulated=True
            )
            self.assertEqual(nav.digest, q["receipt_sha256"])
            untouched = root / "unapproved.json"
            invoke(*flags, "--out", untouched, ok=False)
            save(files["AX04"], asdict(replace(r["AX04"], phase_index=1)))
            invoke(*flags, "--simulated", "--out", untouched, ok=False)
            self.assertFalse(untouched.exists())
            self.assertEqual(
                json.loads(result.read_text())["travel_sha256"], nav.digest
            )
            # Re-pin the changed commission to isolate the pulse-period check from digest refusal.
            changed = {**r, "AX04": replace(r["AX04"], period_ms=5)}
            save(files["AX04"], asdict(changed["AX04"]))
            mismatch = fixture_receipt(bindings(m, changed, loader, "qualified-scope"))
            save(receipt, mismatch)
            flags[flags.index("--receipt-sha256") + 1] = receipt_digest(mismatch)
            reason = invoke(*flags, "--simulated", "--out", untouched, ok=False)
            self.assertIn("pulse periods", reason)
            save(files["AX04"], asdict(replace(changed["AX04"], uid="f" * 24)))
            reason = invoke(*flags, "--simulated", "--out", untouched, ok=False)
            self.assertIn("identity", reason)
            self.assertFalse(untouched.exists())
