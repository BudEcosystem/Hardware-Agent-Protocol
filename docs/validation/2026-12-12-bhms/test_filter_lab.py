"""Exercise the controller's checks with saved operations, independently of the gateway."""
import json
from pathlib import Path

import pytest
from run_filter_lab import agrees, unique_minimum


@pytest.mark.parametrize("record", ["original-python", "checked-python", "checked-node", "checked-node-tools"])
def test_measurements_before_triggering_the_detector(record):
    report = json.loads(Path(__file__).with_name(f"filter-{record}.json").read_text())
    for i, row in enumerate(report["rows"]):
        obs = {name: dict(zip(("quality", "evidence", "value"), values, strict=True))
               for name, values in row["center"]["measurements"].items()}
        # Old gateways labelled the cached samples valid. The controller alone cannot detect that.
        assert agrees(obs, 550) == (i < 3 or (record == "original-python" and i in (7, 8)))
        if len(row["readings"]) == 5:
            assert unique_minimum(row["readings"]) == (None if i in (3, 4, 7, 8) else 550)


def test_command_echo_or_integer_lock_does_not_authorize_acquisition():
    peak = {"quality": "valid", "evidence": "measured", "value": 550}
    lock = {"quality": "valid", "evidence": "measured", "value": True}
    assert agrees({"locked": lock, "observed": peak}, 550)
    assert not agrees({"locked": lock, "observed": {**peak, "evidence": "reported"}}, 550)
    assert not agrees({"locked": {**lock, "value": 1}, "observed": peak}, 550)
    assert not agrees({"locked": lock}, 550)
