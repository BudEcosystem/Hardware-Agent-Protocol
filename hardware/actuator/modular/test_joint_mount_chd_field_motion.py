from hashlib import sha256
import cv2
import numpy as np
import pytest
from joint_mount_chd_field_motion import register, inspect_burst


@pytest.mark.parametrize(
    "knob,dx,dy,want",
    [
        ("focus", 1, -1, "within window"),
        ("focus", -2, 0, "displaced"),
        ("light", 0, 3, "displaced"),
        ("stage_x", 4, 0, "within window"),
        ("stage_y", 0, -3, "within window"),
        ("stage_x", 2, -2, "displaced"),
        ("focus", 6, 0, "unresolved"),
    ],
)
def test_displacement_axes_and_search_boundary(knob, dx, dy, want):
    a = np.random.default_rng(123).integers(0, 1200, (48, 48), dtype=np.uint16)
    b = np.roll(a, (dy, dx), axis=(0, 1)) * 2 + 300
    assert register(a, b, knob)["state"] == want


def test_indeterminate_texture_and_repeated_pattern():
    flat = np.zeros((48, 48), np.uint16)
    assert register(flat, flat, "focus")["state"] == "unresolved"
    tiles = np.tile(
        np.random.default_rng(7).integers(0, 400, (4, 4), dtype=np.uint16), (12, 12)
    )
    assert register(tiles, tiles, "light")["state"] == "unresolved"


def test_single_displaced_shutter_and_receipt_integrity(tmp_path):
    (tmp_path / "frames").mkdir()
    a = np.random.default_rng(7).integers(0, 1000, (48, 48), dtype=np.uint16)
    frames = []
    for i in range(8):
        b = np.roll(a, 3, axis=1) if i == 3 else a
        raw = cv2.imencode(".png", b)[1].tobytes()
        (tmp_path / "frames" / f"camera-{i}.png").write_bytes(raw)
        frames.append(
            dict(seq=i, frame_id=f"camera-{i}", sha256=sha256(raw).hexdigest())
        )
    row = inspect_burst(tmp_path, frames, "focus")
    assert row["state"] == "displaced"
    assert [s["state"] for s in row["samples"]].count("displaced") == 2
    assert row["samples"][4]["first_state"] == "within window"
    assert row["samples"][4]["adjacent"]["state"] == "displaced"
    with pytest.raises(ValueError, match="discontinuous"):
        inspect_burst(tmp_path, frames[:3] + frames[4:] + frames[:1], "focus")
    frames[1]["sha256"] = "bad"
    with pytest.raises(ValueError, match="hash"):
        inspect_burst(tmp_path, frames, "focus")


def test_dim_focus_return_cannot_hide_two_pixel_y_excursion(tmp_path):
    import json
    from joint_mount_chd_field_motion_benchmark import DATA

    folder = DATA["prior dim"]
    captured = json.loads((folder / "result.json").read_bytes())
    burst = captured["motion_bursts"][53]
    assert burst["knob"] == "focus"
    (tmp_path / "frames").mkdir()
    frames = []
    for idx, shot in enumerate(burst["observations"]):
        frame = dict(shot["frame"])
        filename = frame["frame_id"] + ".png"
        raw = (folder / "frames" / filename).read_bytes()
        assert sha256(raw).hexdigest() == frame["sha256"]
        if idx == 3:
            image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
            shifted = cv2.copyMakeBorder(image, 2, 0, 0, 0, cv2.BORDER_REFLECT_101)[:-2]
            raw = cv2.imencode(".png", shifted)[1].tobytes()
            frame["sha256"] = sha256(raw).hexdigest()
        (tmp_path / "frames" / filename).write_bytes(raw)
        frames.append(frame)
    witness = inspect_burst(tmp_path, frames, "focus")
    assert witness["samples"][3]["first_state"] == "within window"
    assert witness["samples"][3]["adjacent"]["state"] == "displaced"
    assert witness["state"] == "displaced"
