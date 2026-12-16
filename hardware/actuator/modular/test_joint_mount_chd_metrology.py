"""Check signed torque and angle extraction independently from synthetic sweeps."""

from math import atan, cos, degrees, radians, tan

import pytest

from joint_mount_chd_metrology_readout import META, readout


def setup_reading(deg):
    # Master indexed at 90 degrees. Both probes share a 0.1 mm translation.
    r = dict.fromkeys(META, 0)
    r.update(
        probe_span_mm=160,
        load_radius_mm=100,
        minus_read_mm=0.18 + 80 * tan(radians(deg)),
        minus_tare_mm=0.08,
        plus_read_mm=0.20 - 80 * tan(radians(deg)),
        plus_tare_mm=0.10,
        external_datum_deg=90,
        stator_motion_arcmin=1,
        load_direction=-1,
        plus_force_n=40,
        minus_force_n=40,
        plus_line_offset_deg=0,
        minus_line_offset_deg=0,
    )
    limits = dict(
        head_error_mm=0.001,
        tare_error_mm=0.001,
        span_error_mm=0.02,
        datum_error_arcmin=0.05,
        stator_error_arcmin=0.05,
        plate_allowance_arcmin=0.02,
        radius_error_mm=0.05,
        line_error_deg=0.5,
        force_error_n=0.1,
        head_force_difference_n=0.2,
        max_net_pull_n=2,
        max_travel_deg=0.5,
    )
    return r, limits


@pytest.mark.parametrize("deg", [-0.4, 0, 0.4])
def test_raw_pair_against_extreme_errors(deg):
    raw, limits = setup_reading(deg)
    m = readout(raw, limits)
    assert m["reference_deg"] == pytest.approx(90 + deg - 1 / 60, abs=1e-12)
    assert m["external_torque_nm"] == pytest.approx(-8 * cos(radians(deg)))
    for sign in [-1, 1]:
        for span in [159.98, 160.02]:
            d = degrees(atan((160 * tan(radians(deg)) + sign * 0.004) / span))
            error = abs(90 + d - 1 / 60 - m["reference_deg"]) * 60 + 0.12
            assert error <= m["reference_uncertainty_arcmin"] + 1e-11
        t = (
            -2
            * (100 + sign * 0.05)
            / 1000
            * (40 + sign * 0.1)
            * cos(radians(deg + sign * 0.5))
        )
        assert abs(m["external_torque_nm"] - t) + 0.016 <= m["torque_uncertainty_nm"]


def test_two_pulls_can_be_balanced_in_magnitude_but_not_direction():
    r, limits = setup_reading(0)
    r.update(plus_line_offset_deg=2.0, minus_line_offset_deg=-2.0)
    with pytest.raises(ValueError, match="net pull"):
        readout(r, limits)
