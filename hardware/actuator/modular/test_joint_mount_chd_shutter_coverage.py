import numpy as np
import pytest
from gige_transport import GigECamera
from joint_mount_chd_shutter_coverage import (
    Excursion,
    Scene,
    ShutterTable,
    sensor_counts,
)
from joint_mount_chd_shutter_qualification import local_integral


@pytest.mark.parametrize(
    "start,end,want", [(20, 40, False), (40, 41, True), (59, 60, True), (60, 61, False)]
)
def test_shutter_intersection_at_edges(start, end, want):
    event = Excursion(40, 20)
    assert event.intersects(start, end) == want
    np.testing.assert_allclose(
        event.shift([39, 40, 45, 50, 55, 60, 61]), [0, 0, 3, 3, 3, 0, 0]
    )


def test_partial_windows_match_explicit_integral_and_unseen_event():
    class LinearScene:
        class camera:
            reference_ms = 20
            electrons_per_dn = 4
            read_noise_dn = 0.7

        rates = {}

        def rate(self, t, dx):
            return np.array([[12 + 0.5 * t + 2 * dx, 20 + 0.2 * t]])

    scene = LinearScene()
    event = Excursion(40, 8)
    table = ShutterTable(scene, event)
    for a, b in [(21.35, 27.75), (39.2, 46.125), (42.2, 42.6), (47.6, 48.2)]:
        local = local_integral(scene, a, b, event)
        np.testing.assert_allclose(
            table.primitive(b) - table.primitive(a), local, atol=1e-9
        )
        assert np.array_equal(
            table.exposure(a, b, 1), sensor_counts(scene.camera, local, 1)
        )
    a, b = 21.35, 27.75
    clean = (b - a) * np.array([[12 + 0.5 * (a + b) / 2, 20 + 0.2 * (a + b) / 2]])
    np.testing.assert_allclose(local_integral(scene, a, b, event), clean)
    with pytest.raises(ValueError, match="exceeded"):
        table.exposure(0, 2000, 1)


def test_recorded_bead_matches_existing_integrator_at_aligned_shutter():
    scene = Scene("bright")
    a, b = 200, 220
    path = np.stack(
        [np.interp(np.arange(a, b + 1), scene.times, col) for col in scene.poses.T],
        axis=1,
    )
    expected = scene.camera.integrate(path, 20, 123, 1)
    assert np.array_equal(scene.exposure(a, b, None, 123), expected)


def test_native_roi_mode_preserves_full_frame_modes(tmp_path):
    program = tmp_path / "fixture"
    program.touch()
    opts = dict(
        exposure_ms=lambda: 8,
        serial="test",
        timed_shutter=True,
        mono12=True,
        shared_frames=True,
        live_shutter=True,
    )
    small = GigECamera(program, **opts, jumbo=True, roi_poll_hz=1000)
    assert small.shutter_mode == "roi-mono12-integrated-1khz-jumbo"
    large = GigECamera(program, **opts, side="1282x1026", jumbo=True, paced=True)
    assert large.shutter_mode == "timed-56-mono12-mmap-paced-integrated"
    with pytest.raises(ValueError):
        GigECamera(program, **opts, side=384, roi_poll_hz=1000)


def test_clean_camera_cannot_advance_on_a_missing_shutter(tmp_path):
    import json
    import os
    from joint_mount_chd_shutter_online import OUT, assess, qualification

    enrolled = OUT / "native-buffered/10-5/bright/clean"
    record = json.loads((enrolled / "capture.json").read_bytes())
    profile = qualification()
    assert assess(enrolled, profile)["accepted"]
    assert not assess(enrolled, dict(profile, meets_20ms_screen=False))["accepted"]
    # Remove the final shutter. The received frames still have valid pixels,
    # monotone timestamps and consecutive frame IDs.
    record["frames"].pop()
    for frame in record["frames"]:
        name = f"{frame['slot']}.png"
        os.symlink((enrolled / name).resolve(), tmp_path / name)
    (tmp_path / "capture.json").write_text(json.dumps(record))
    result = assess(tmp_path, profile)
    assert result["image_status"] == "within window"
    assert not result["complete_slots"]
    assert not result["accepted"]
