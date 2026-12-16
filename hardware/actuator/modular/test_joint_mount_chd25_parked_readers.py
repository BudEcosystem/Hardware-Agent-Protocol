"""Check that fresh images cannot mask drift on an idle microscope dial."""

import pytest

from joint_mount_chd25_four_knob_trial import STATIONS, parked_reader_check


def sample(label, **updates):
    dials = dict.fromkeys(STATIONS, 0.0)
    dials.update(updates)
    return dict(label=label, dials=dials)


def test_idle_drift_survives_last_stroke():
    observations = [
        sample("initial"),
        sample("light-stroke", light=15),
        sample("focus-stroke", focus=20, light=15.4),
        sample("focus-stroke", focus=22, light=15.8),
    ]
    result = parked_reader_check(observations, observations[-1]["dials"])
    assert result["reference_deg"]["focus"] == 22
    assert result["reference_deg"]["light"] == 15
    assert result["delta_deg"]["light"] == pytest.approx(0.8)
    assert not result["within_window"]


@pytest.mark.parametrize("station", list(STATIONS))
@pytest.mark.parametrize(
    "offset, passes", [(0.0, True), (0.599, True), (-0.6, False), (5, False)]
)
def test_park_window(station, offset, passes):
    assert (
        parked_reader_check(
            [sample("initial")], sample("parked", **{station: offset})["dials"]
        )["within_window"]
        is passes
    )
