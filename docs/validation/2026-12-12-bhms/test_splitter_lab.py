"""Probe the independent answer reviewer with changed evidence, without calling a model."""
import copy
import json
from pathlib import Path

import pytest

from bhms.bridges import ToolResult
from bhms.bridges.ollama_tools import OllamaStep
from run_splitter_lab import check_answer


@pytest.fixture
def sample():
    run = json.loads(Path(__file__).with_name("splitter-measure.json").read_text())[0]
    steps = []
    for raw in run["steps"]:
        data = {key: raw[key] for key in ("devices", "observations") if key in raw}
        steps.append(OllamaStep(raw["tool"], raw["arguments"], ToolResult(raw["summary"], data)))
    assert check_answer("Pine", steps, "right 40%").verdict == "verified"
    return steps


@pytest.mark.parametrize("claim", ["left 60%", "right 72%", "right NaN%", "right 40% extra", "40%", ""])
def test_only_a_supported_answer_is_accepted(sample, claim):
    assert check_answer("Pine", sample, claim).verdict == "incomplete"


@pytest.mark.parametrize("change", [
    {"unit": "W"}, {"ageMs": 1001}, {"quality": "invalid"}, {"value": float("nan")}, {"value": True},
])
def test_bad_or_unusable_measurement_ends_review(sample, change):
    sample[-1].result.data["observations"]["right"].update(change)
    assert check_answer("Pine", sample, "right 40%").verdict == "abort"


def test_another_meter_cannot_substitute_for_the_user_requested_one(sample):
    sample[-1].arguments["device_id"] = "output/another"
    assert check_answer("Pine", sample, "right 40%").verdict == "abort"


def test_measurement_must_follow_the_selector_and_belong_to_the_current_choice(sample):
    select, incident, power = sample[-3:]
    before = sample[:-3] + [incident, power, select]
    assert check_answer("Pine", before, "right 40%").verdict == "incomplete"
    later = copy.deepcopy(select)
    later.result.data["observations"]["selected_port"]["value"] = "left"
    assert check_answer("Pine", [*sample, later], "right 40%").verdict == "incomplete"
    assert check_answer("Pine", [*sample, later], "left 40%").verdict == "incomplete"


def test_a_changed_instrument_description_cannot_validate_an_earlier_reading(sample):
    changed = copy.deepcopy(sample[-4])
    changed.result.data["devices"][0]["digest"] = "sha256:" + "1" * 64
    assert check_answer("Pine", [*sample, changed], "right 40%").verdict == "abort"
