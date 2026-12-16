import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from assembly_scan.driver_trial import enrollment, record, sign
from assembly_scan.fixture import Fixture
from assembly_scan.reader import Commissioning
from kit import ROOT, Layout


@pytest.fixture
def bench(tmp_path):
    layout = Layout.read(ROOT / "generated/seam-service/guard-layout.json")
    fixture = Fixture(layout, tmp_path / "bench")
    key = Ed25519PrivateKey.generate()
    enrollment(fixture, key)
    folder = fixture.root / "initial"
    doc = record(layout, folder, fixture.installation, "seated")
    return fixture, folder, key, doc


def guard_for(f, folder):
    return Commissioning(f.layout, folder, f.contact, f.installation)


@pytest.mark.parametrize(
    "fault",
    [
        "partial",
        "duplicate",
        "bool_station",
        "reordered_samples",
        "missing_signature",
        "bad_signature",
        "wrong_key",
        "profile",
        "scan_hash",
        "enrollment_hash",
        "payload_type",
        "invalid_profile_config",
        "missing_sample",
        "non_numeric",
    ],
)
def test_enrolled_driver_rejects_malformed_and_substituted_evidence(bench, fault):
    f, folder, key, doc = bench
    first = doc["stations"][0]
    if fault == "partial":
        doc["stations"].pop()
    elif fault == "duplicate":
        doc["stations"][1] = first
    elif fault == "bool_station":
        first["station"] = True
    elif fault == "missing_sample":
        first["samples"].pop()
    elif fault == "non_numeric":
        first["samples"][0][1] = "20"
    elif fault == "reordered_samples":
        first["samples"].reverse()
    elif fault == "wrong_key":
        key = Ed25519PrivateKey.generate()
    elif fault == "profile":
        doc["service_profile"] = "unknown"
    elif fault == "scan_hash":
        doc["scan_sha256"] = "0" * 64
    elif fault == "enrollment_hash":
        doc["installation_sha256"] = "0" * 64
    elif fault == "payload_type":
        doc = []
    elif fault == "invalid_profile_config":
        release = json.loads(f.installation.read_bytes())
        release["driver_witness"] = None
        f.installation.write_text(json.dumps(release))
    sign(folder, key, doc)
    if fault == "missing_signature":
        (folder / "driver.sig").unlink()
    elif fault == "bad_signature":
        (folder / "driver.json").write_bytes(
            (folder / "driver.json").read_bytes() + b" "
        )
    guard = guard_for(f, folder)
    with pytest.raises(ValueError):
        guard.require()
    assert guard.receipt is None


def test_enrolled_success_then_new_epoch_requires_new_witness(bench):
    f, folder, key, doc = bench
    sign(folder, key, doc)
    guard = guard_for(f, folder)
    assert guard.require() == doc["epoch"]
    assert guard.receipt["driver_witness"]["stations"] == 4
    f.open()
    new = f.acquire("refitted")
    with pytest.raises(ValueError):
        guard.require()
    sign(new, key, doc)
    guard.refresh(new)
    with pytest.raises(ValueError, match="differs"):
        guard.require()


def test_unenrolled_arm_has_no_driver_claim(tmp_path):
    f = Fixture(
        Layout.read(ROOT / "generated/seam-service/guard-layout.json"),
        tmp_path / "bench",
    )
    assert f.guard.require()
    assert "driver_witness" not in f.guard.receipt
