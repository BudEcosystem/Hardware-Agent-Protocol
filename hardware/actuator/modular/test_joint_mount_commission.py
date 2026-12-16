"""Check independent depth evidence and its binding to a particular installation."""

import json
import pytest

from joint_mount_commission import BUILD
from joint_mount_depth import evaluate, incoming, sample, enroll, verify
from kit import Layout


@pytest.fixture
def setup():
    return Layout.read(BUILD / "layout.json"), json.loads(
        (BUILD / "depth-check/fit.json").read_text()
    )


@pytest.mark.parametrize("seed", [3, 41, 2026])
def test_interval_contains_each_simulated_post_and_holds_short_stock(setup, seed):
    layout, fit = setup
    for short in (False, True):
        packet, truth = sample(layout, fit, short, seed)
        measured = evaluate(layout, packet)
        assert measured["failed"] == ([fit["instance"]] if short else [])
        assert len(measured["withheld_step_intervals_mm"]) == 6
        for n, (lo, hi) in measured["post_intervals_mm"].items():
            assert lo <= truth[n] <= hi


@pytest.mark.parametrize(
    "invalid",
    [
        "missing",
        "swapped",
        "nan",
        "boolean",
        "reused timestamp",
        "midpoint",
        "masters",
        "placement",
    ],
)
def test_inconsistent_raw_sweeps_do_not_release(setup, invalid):
    layout, fit = setup
    packet, _ = sample(layout, fit, False, 418)
    rows = packet["readings"]
    if invalid == "missing":
        rows.pop(0)
    elif invalid == "swapped":
        rows[9], rows[10] = rows[10], rows[9]
    elif invalid == "nan":
        rows[12]["indicated_mm"] = float("nan")
    elif invalid == "boolean":
        rows[12]["indicated_mm"] = True
    elif invalid == "reused timestamp":
        rows[12]["time"] = rows[11]["time"]
    elif invalid == "midpoint":
        rows[4]["indicated_mm"] += 0.3
    elif invalid == "masters":
        rows[1]["indicated_mm"] += 0.3
    else:
        rows[9]["indicated_mm"] += 0.2
    with pytest.raises(ValueError):
        evaluate(layout, packet)


def test_new_installation_rejects_saved_measurements_and_modified_raw_bytes(
    setup, tmp_path
):
    layout, fit = setup
    filename = tmp_path / "installation.json"
    filename.write_text("{}")
    build, packet = incoming(layout, fit)
    enroll(layout, filename, (build, packet))
    config = json.loads(filename.read_text())["post_depth"]
    assert len(verify(layout, filename, config)["post_intervals_mm"]) == 16
    fresh, _ = incoming(layout, fit)
    enroll(layout, filename, (fresh, packet))
    config = json.loads(filename.read_text())["post_depth"]
    with pytest.raises(ValueError, match="different build"):
        verify(layout, filename, config)
    raw = tmp_path / "post-depth.json"
    raw.write_bytes(raw.read_bytes() + b" ")
    with pytest.raises(ValueError, match="differs from enrollment"):
        verify(layout, filename, config)
    with pytest.raises(ValueError, match="registered build"):
        enroll(layout, filename, ("Z" * 32, packet))


def test_registered_wrist_program_is_specific_to_its_mount(setup):
    from assembly_scan.scan_motion.reader import load_program
    from kit import ROOT

    layout, _ = setup
    previous = Layout.read(ROOT / "layouts/pickup-rack.json")
    _, old_hash = load_program("pickup-rack-wrist", previous.identity)
    plan, new_hash = load_program("pickup-rack-wrist", layout.identity)
    assert plan["assembly"] == layout.identity and old_hash != new_hash
    with pytest.raises(ValueError, match="differs from enrolled assembly"):
        load_program("pickup-rack-wrist", layout.identity, old_hash)
    with pytest.raises(ValueError, match="differs from enrolled assembly"):
        load_program("pickup-rack-wrist", previous.identity, new_hash)


def test_capture_publishes_pin_before_first_motion_and_preserves_existing_pin(
    tmp_path, monkeypatch
):
    from assembly_scan.scan_motion import carriage_camera_release as release

    route = tmp_path / "route.json"
    route.write_text(
        json.dumps(
            {
                "connected": ["test"],
                "unreachable_transfers": [],
                "waypoints": [{"x": [0], "shutter": None}],
            }
        )
    )
    monkeypatch.setattr(release, "targets", lambda: ["test"])
    monkeypatch.setattr(release, "check_cycles", lambda _plan: None)
    monkeypatch.setattr(release, "context", lambda *_args: {})
    record = tmp_path / "pre-acquisition.txt"

    def stop_at_first_motion(mesh, stage, *, capture):
        assert stage == "motion" and record.read_text().strip() == release.digest(
            capture / "enrollment.json"
        )
        raise RuntimeError("interrupted motion")

    monkeypatch.setattr(release, "batch_run", stop_at_first_motion)
    with pytest.raises(RuntimeError, match="interrupted motion"):
        release.capture(None, tmp_path / "first", route, pin_record=record)
    assert not (tmp_path / "first/signature.json").exists()
    enrolled = record.read_bytes()
    with pytest.raises(FileExistsError):
        release.capture(None, tmp_path / "again", route, pin_record=record)
    assert (
        record.read_bytes() == enrolled
        and not (tmp_path / "again/signature.json").exists()
    )
