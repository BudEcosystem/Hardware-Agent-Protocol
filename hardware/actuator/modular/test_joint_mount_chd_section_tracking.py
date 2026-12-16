import subprocess
from types import SimpleNamespace

import pytest

from fieldbus import nmotion_feedback as feedback
from joint_mount_chd_section_tracking import features, shift_for, centered
from rack_bead_focus import Inconclusive


def burst(x=23.1, y=20.4, peak=394):
    return [dict(bead_center_px=[x, y + dy], peak_dn=peak) for dy in (-0.02, 0, 0.02)]


def test_section_requires_photometric_and_spatial_repeatability():
    original = burst()
    assert not centered(original)
    assert shift_for(original, burst(23.1, 20.42)).tolist() == [0, -3]
    for bad in (burst(peak=405), burst(y=21.1), burst(peak=4090), burst(peak=1)):
        with pytest.raises(Inconclusive):
            shift_for(original, bad)
    with pytest.raises(Inconclusive, match="exceeds"):
        shift_for(burst(y=15), burst(y=15))
    with pytest.raises(Inconclusive, match="unstable"):
        features([*original[:2], *burst(y=22)[:1]])


def feedback_api(reads, node=23, kind=1):
    closed = []
    iface = SimpleNamespace(
        getConnectedDevices=lambda: {23: kind}, close=lambda: closed.append(True)
    )
    default = {
        "NodeId": (0, node),
        "HardwareVersion": (0, 1, 2, 3, 4),
        "FirmwareVersion": (0, 3, 2, 1),
        "MotorTemperature": (0, 34.0),
        "MotorPosition": (0, -2.0),
        "OutputPosition": (0, -7.2),
        "OutputTorque": (0, -0.31),
    }
    device = SimpleNamespace(
        isConnected=lambda: True,
        **{"get" + k: (lambda v=v: v) for k, v in (default | reads).items()},
    )
    sdk = SimpleNamespace(
        getValidNLinkInterfaces=lambda: ["port"],
        getCurrentLibraryVersion=lambda: "test",
        USBInterface=lambda port: iface,
        Actuator=lambda n, i: device,
        ret_status_t=SimpleNamespace(RETURN_OK=0),
    )
    return sdk, closed


@pytest.mark.parametrize(
    "reads,node,kind,expected",
    [
        ({}, 23, 1, "feedback_read"),
        ({}, 24, 1, "node_mismatch"),
        ({}, 23, 2, "other_device_type"),
        ({"OutputTorque": (5, 0.0)}, 23, 1, "read_failed"),
        ({"OutputPosition": (0, float("nan"))}, 23, 1, "invalid_feedback"),
    ],
)
def test_feedback_rejects_wrong_nodes_or_invalid_getters(reads, node, kind, expected):
    sdk, closed = feedback_api(reads, node, kind)
    r = feedback.sample(sdk, "port", 23)
    assert r["status"] == expected and closed == [True]
    if expected == "feedback_read":
        assert (
            r["readings"]["motor_turns"]["value"] == -2
            and r["readings"]["output_degrees"]["value"] == -7.2
        )
    if expected == "read_failed":
        assert (
            r["field"] == "output_torque_nm" and "output_torque_nm" not in r["readings"]
        )


def test_feedback_worker_must_exit_cleanly(monkeypatch):
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            returncode=1, stdout='{"status":"feedback_read"}', stderr="failed"
        ),
    )
    assert feedback.inspect_host()["status"] == "transport_failed"

    def expired(*a, **k):
        raise subprocess.TimeoutExpired("worker", 2)

    monkeypatch.setattr(subprocess, "run", expired)
    assert feedback.inspect_host()["status"] == "transport_timeout"


def test_section_translation_and_return_compare_full_two_dimensional_images(
    tmp_path, monkeypatch
):
    import asyncio
    from hashlib import sha256
    from bead_volume import SCALE
    from joint_mount_chd_detector_sampling import DetectorSampling
    from joint_mount_chd_lateral import patch
    from joint_mount_chd_section_tracking import SectionTrackingInspection
    from test_joint_mount_chd_lateral import spot

    rig = object.__new__(SectionTrackingInspection)
    rig.folder = tmp_path
    (tmp_path / "frames").mkdir()
    rig.sampling = {"sections": []}
    rig.restore_xy = {}
    rig.section_events = []
    rig.dials = dict(focus=0.0, stage_x=0.0, stage_y=0.0, light=0.0)
    rig.donor_images = [patch(spot(23.1, 23.4), [23.1, 23.4])] * 2
    sequence = []

    def acquire(y):
        out = []
        for row in burst(23.1, y):
            n = str(len(sequence))
            sequence.append(n)
            raw = spot(*row["bead_center_px"])
            (tmp_path / "frames" / (n + ".png")).write_bytes(raw)
            out.append(dict(row, frame_id=n, sha256=sha256(raw).hexdigest()))
        rig.last = out[-1]
        return out

    async def move(self, axis, target):
        self.dials[axis] = target
        expected_y = 20.4 if self.dials["focus"] == 50 else 23.4
        return acquire(expected_y - self.dials["stage_y"] * SCALE[1])

    async def capture():
        return acquire(20.4)

    monkeypatch.setattr(DetectorSampling, "position", move)
    rig.capture = capture
    assessed = asyncio.run(rig.position("focus", 50.0))
    assert centered(assessed) and rig.section_events[0]["offset_px"] == [0, -3]
    assert rig.section_events[0]["minimum_patch_correlation"] > 0.999
    rig.sampling["sections"] = [{}] * 5
    returned = asyncio.run(rig.position("focus", 37.5))
    assert centered(returned) and rig.dials["stage_y"] == 0 and not rig.restore_xy
    assert rig.section_events[0]["restored"] != returned[-1]["frame_id"]
    with pytest.raises(Inconclusive, match="winning section"):
        asyncio.run(rig.position("focus", 50.0))


def test_classical_bus_occupancy_includes_intermission_and_stuffing():
    from joint_mount_chd_bus import frame_bound

    assert frame_bound(11, 8) == (111, 135)
    assert frame_bound(29, 8) == (131, 160)
    assert frame_bound(11, 0) == (47, 55)
    for bits, size in [(18, 8), (11, 9), (29, -1)]:
        with pytest.raises(ValueError):
            frame_bound(bits, size)
