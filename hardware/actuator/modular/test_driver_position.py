import json
import shutil

import cv2
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import numpy as np
import pytest

from assembly_scan.driver_position import centers, geometry, inspect, LEVELS, projection
from assembly_scan.driver_witness import verify
from assembly_scan.reader import Commissioning, digest
from kit import Layout, ROOT


OUT = ROOT / "generated/driver-position"
SOURCE = OUT / "surface/seated"
LAYOUT = Layout.read(ROOT / "generated/seam-service/guard-layout.json")


def inputs():
    folder = SOURCE / "refitted"
    driver = (folder / "driver.json").read_bytes()
    cfg = json.loads((SOURCE / "installation.json").read_bytes())["driver_witness"]
    meta = json.loads((folder / "tracker.json").read_bytes())
    return folder, driver, cfg, meta


def test_runtime_replays_position_and_revokes_on_open(tmp_path):
    contact = tmp_path / "contact"
    shutil.copy(SOURCE / "service-contact", contact)
    guard = Commissioning(
        LAYOUT, SOURCE / "refitted", contact, SOURCE / "installation.json"
    )
    assert guard.require()
    assert guard.receipt["driver_witness"]["position_tracker"]["exposures"] == 72
    contact.write_text("open\n")
    with pytest.raises(ValueError):
        guard.require()


@pytest.mark.parametrize(
    "fault", ["signature", "lost_tracker", "downgrade", "repeated_key", "unknown_key"]
)
def test_stronger_profile_requires_two_enrolled_keys_and_sources(tmp_path, fault):
    folder, driver, cfg, _ = inputs()
    doc = json.loads(driver)
    for path in folder.iterdir():
        if path.is_file():
            (tmp_path / path.name).symlink_to(path)
    if fault == "signature":
        sig = tmp_path / "tracker.sig"
        sig.unlink()
        sig.write_bytes(b"\x00" * 64)
    elif fault == "lost_tracker":
        cfg.pop("position_tracker")
    elif fault == "downgrade":
        from assembly_scan.driver_witness import PROFILE

        cfg["profile"] = PROFILE
    elif fault == "repeated_key":
        cfg["position_tracker"]["public_key"] = cfg["public_key"]
    else:
        cfg["position_tracker"]["public_key"] = (
            Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()
        )
    with pytest.raises(ValueError):
        verify(cfg, LAYOUT, tmp_path, doc)


@pytest.mark.parametrize(
    "fault",
    [
        "stale_driver",
        "missed_pulse",
        "duplicate_pulse",
        "shuffle",
        "tamper",
        "missing_frame",
    ],
)
def test_tracker_rejects_crossed_strokes_and_changed_frames(tmp_path, fault):
    folder, driver, cfg, meta = inputs()
    cap = meta["captures"][2]
    key = Ed25519PrivateKey.generate()
    tracker = cfg["position_tracker"]
    tracker["public_key"] = key.public_key().public_bytes_raw().hex()
    for path in folder.glob("*.png"):
        (tmp_path / path.name).symlink_to(path)
    if fault == "stale_driver":
        meta["driver_sha256"] = digest(driver + b" ")
    elif fault == "duplicate_pulse":
        cap["trigger_ids"][2] = meta["captures"][0]["trigger_ids"][2]
    elif fault == "missed_pulse":
        cap["trigger_ids"].pop(3)
    elif fault == "shuffle":
        cap["trigger_ids"].reverse()
    else:
        path = tmp_path / (cap["trigger_ids"][0] + "-left.png")
        path.unlink()
        if fault == "tamper":
            path.write_bytes(b"changed")
    data = json.dumps(meta).encode()
    (tmp_path / "tracker.json").write_bytes(data)
    (tmp_path / "tracker.sig").write_bytes(key.sign(data))
    with pytest.raises((ValueError, OSError)):
        inspect(tmp_path, tracker, LAYOUT, driver, json.loads(driver)["stations"])


def test_ambiguous_view_or_unobservable_stereo_cannot_locate_driver():
    folder, _, cfg, meta = inputs()
    row = meta["captures"][0]
    setup = cfg["position_tracker"]["setups"][row["setup"]]
    image = cv2.imread(str(folder / (row["trigger_ids"][0] + "-left.png")), 0)[
        :320
    ].copy()
    ref_pixels = projection(
        np.array(setup["projection"][0]), np.array(setup["reference_mm"])
    )
    pts = centers(image, ref_pixels)
    assert pts.shape == (6, 2)
    with pytest.raises(ValueError):
        geometry(
            [image, image],
            [np.array(setup["projection"][0])] * 2,
            np.array(setup["reference_mm"]),
        )
    cv2.circle(image, (20, 20), 4, LEVELS[-1], -1)
    with pytest.raises(ValueError):
        centers(image, ref_pixels)


def test_depth_buffer_clips_triangles_and_preserves_nearest_surface():
    from assembly_scan.tracker_render import draw

    image = np.zeros((10, 10), np.uint8)
    depth = np.zeros_like(image, dtype=np.float32)
    P = np.column_stack([np.eye(3), np.zeros(3)])
    front = np.array([[[0.0, 0.0, 0.5], [14.0, 0.0, 2.0], [0.0, 14.0, 2.0]]])
    back = np.array([[[0.0, 0.0, 4.0], [28.0, 0.0, 4.0], [0.0, 28.0, 4.0]]])
    draw(image, depth, P, front, 123)
    draw(image, depth, P, back, 42)
    assert image[3, 3] == 123 and image[0, 0] == 42 and image[9, 9] == 0


def test_seated_height_refuses_bare_seat_but_identical_height_is_ambiguous():
    for name, admitted in (
        ("bare-control", True),
        ("bare-seated", False),
        ("bare-at-nominal", True),
    ):
        folder = OUT / "stack" / name
        truth = json.loads((folder / "fixture-truth.json").read_bytes())
        assert [r["reported"] for r in truth if not r["washer_present"]] == [[1, 3]]
        guard = Commissioning(
            LAYOUT,
            folder / "refitted",
            folder / "service-contact",
            folder / "installation.json",
        )
        assert bool(guard.receipt) == admitted
        if not admitted:
            assert "height outside" in guard.error
