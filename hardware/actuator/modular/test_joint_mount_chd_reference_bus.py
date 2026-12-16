import numpy as np
import pytest

from joint_mount_chd_reference_audit import independent_segment
from joint_mount_chd_reference_bus import Timing, ReferenceBus
from joint_mount_chd_layout import CandidateLayout
from joint_mount_chd_seat_target import COUNT_DEG, register_seat
from joint_mount_chd_strip_audit import ROOT
from pickup_rack import RADIUS, HEIGHT, LENGTH, world_point, target


@pytest.mark.parametrize("mode", ["immediate", "buffered"])
@pytest.mark.parametrize("rate,bitrate", [(100, 500000), (250, 500000), (500, 1000000)])
def test_serial_delivery_and_local_execution(mode, rate, bitrate):
    cfg = Timing(mode, rate, bitrate)
    initial = np.array([3.2303, -2.7453, 4.3129, 6.0937])
    end = np.array([8.4714, -5.6727, 4.9873, -1.3268])
    bus = ReferenceBus(cfg)
    actual = bus.references(np.deg2rad(initial), np.deg2rad(end), 1.19, 760, 0.002)
    expected, wire = independent_segment(initial, end, 1.19, 760, 0.002, cfg)
    np.testing.assert_allclose(actual, expected, atol=1e-12, rtol=0)
    assert bus.segments[0]["wire_sha256"] == wire


@pytest.mark.parametrize(
    "cfg,reason",
    [
        (Timing(rate_hz=500), "publication period"),
        (Timing(), "unavailable"),
    ],
)
def test_six_axes_require_capacity_and_on_time_delivery(cfg, reason):
    bus = ReferenceBus(cfg)
    with pytest.raises(ValueError, match=reason):
        bus.references(np.zeros(6), np.ones(6) * 0.01, 1.19, 760, 0.002)
    assert not bus.segments


@pytest.mark.parametrize("azimuth", [-30, -10, 10, 30, 50])
def test_socket_target_stays_inside_unchanged_seating_gate(azimuth):
    layout = CandidateLayout.read(ROOT.parent / "layout.json")
    nominal = target(azimuth, seated=True, roll=19.67)
    registered = register_seat(layout, nominal)
    count = np.array(registered[:3]) / COUNT_DEG
    np.testing.assert_allclose(count, np.rint(count), rtol=0, atol=1e-10)
    assert registered[3] == nominal[3]
    frame = layout.frames(registered)[1]
    seat = world_point(azimuth, RADIUS - LENGTH, HEIGHT)
    assert np.linalg.norm(frame[:3, 3] - seat) < 0.05
    assert (
        np.linalg.norm(
            frame[:3, 3] + LENGTH * frame[:3, 2] - world_point(azimuth, RADIUS, HEIGHT)
        )
        < 0.05
    )
