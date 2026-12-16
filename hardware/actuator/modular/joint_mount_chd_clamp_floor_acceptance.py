"""Check the paired microscope experiments, redistribution and scoped force comparison together."""

from tempfile import TemporaryDirectory
from pathlib import Path

import numpy as np
from joint_mount_chd_clamp_motion import CASE, DATA, DEST, acceptance, read
from joint_mount_chd_clamp_pad_trial import FEET, survey
from joint_mount_chd_clamp_level import assess
from joint_mount_chd_pad_capture import analyze


def run():
    names = ("balanced", "diagonal", "releveled", "guide-zone")
    ids = set()
    rows = {}
    for name in names:
        p = DEST / name
        report = read(p / "verified.json")
        live = read(p / CASE / "result.json")
        m = read(p / "installation.json")
        assert m["state"] == "acquired" and m["capture"][
            "files"
        ] == acceptance.capture_files(p / CASE, 2)
        assert (
            report["work_order"] == name
            and report["outcome"] == live["answer"]["outcome"]
        )
        replies = {r["result_id"] for r in live["trace"]}
        assert len(replies) == report["replies"] and not (ids & replies)
        ids |= replies
        assert (
            live["assembly"] == read(DATA / "result.json")["assembly"]
            and live["model"] == "qwen2.5vl:3b"
        )
        lower = survey(p / "survey.csv")
        readings = lower + 2.0
        np.testing.assert_allclose(readings @ FEET, [0, 0], atol=1e-10)
        np.testing.assert_allclose(readings.sum(), 60 * 9.81, atol=1e-10)
        if name == "diagonal":
            assert (
                report["reconciled"]["net_arm_endpoint"] == "same_endpoint"
                and live["arm_moves"][-1]["phase"] == "index focus"
                and report["independent_wrench_exceeds_lower_preload"]
                and report["worst"]["moving_reserve_n"] > 0
            )
        else:
            assert report["steps"]["acknowledged_steps"] == len(
                live["motion_bursts"]
            ) and all(abs(v) < 0.25 for v in report["specimen_error_um"])
            assert (
                report["last_phase"] == "park"
                and report["max_loaded_socket_error_mm"] < 0.25
            )
        rows[name] = {
            k: report[k]
            for k in (
                "outcome",
                "operations",
                "images",
                "replies",
                "verified_segments",
                "verified_motion_and_stop_samples",
                "last_phase",
            )
        }
        rows[name]["minimum_reserve_n"] = report["worst"]["reserve_n"]
        rows[name]["source_sha256"] = acceptance.digest(p / "verified.json")
    assert (DEST / "guide-zone/survey.csv").read_bytes() == (
        DEST / "diagonal/survey.csv"
    ).read_bytes()
    correction = read(DEST / "releveled/adjustment.json")
    orig = assess(DEST / "diagonal/survey.csv", 5, 1)
    assert all(orig[k] == correction[k] for k in orig)
    np.testing.assert_allclose(
        survey(DEST / "releveled/survey.csv") - survey(DEST / "diagonal/survey.csv"),
        orig["adjust_reading_by_n"],
    )
    broad = read(DEST / "floor-study.json")
    zoned = read(DEST / "guide-zones.json")
    assert zoned["refusal_sample"]["possible_guide_contact"] is False
    # Same optical work order can contain extra inference retries. Check the
    # mechanically screened maxima against the archived independent campaign.
    for n in ("balanced", "releveled"):
        np.testing.assert_allclose(
            read(DEST / n / "verified.json")["peak_pad_demand_n"],
            broad["combined_per_foot_demand_n"],
            atol=1e-3,
            rtol=0,
        )
    scoped = np.max([r["per_foot_demand_n"] for r in zoned["rows"].values()], axis=0)
    # The fresh agent can request a different number of fine wrist steps.
    # Its four demands were independently reproduced from its own camera-
    # synchronized trajectory. Report how the changed path affects the peaks.
    fresh = np.asarray(read(DEST / "guide-zone/verified.json")["peak_pad_demand_n"])
    assert np.all(fresh < survey(DEST / "guide-zone/survey.csv"))
    cap = DEST / "capture"
    for n, expected in (("diagonal", "outside"), ("releveled", "inside")):
        r = analyze(cap / (n + ".csv"), read(cap / "example-settings.json"))
        assert (
            r["status"] == expected
            and r["samples_per_pad"]
            == read(cap / (n + "-analysis.json"))["samples_per_pad"]
        )
    # Fault controls use the same twelve-channel record as the healthy case.
    settings = read(cap / "example-settings.json")
    raw = (cap / "releveled.csv").read_text().splitlines()
    faults = {}
    with TemporaryDirectory() as temp:
        path = Path(temp) / "damaged.csv"
        for name, lines in (
            ("missing_pad", raw[:3] + raw[4:]),
            ("duplicate_pad", raw[:2] + raw[1:]),
            ("missing_tick", raw[:5] + raw[9:]),
            ("truncated_hold", raw[:-12]),
        ):
            path.write_text("\n".join(lines) + "\n")
            try:
                analyze(path, settings)
            except ValueError as exc:
                faults[name] = str(exc)
            else:
                raise AssertionError(name + " was accepted")
    uncertain = analyze(
        cap / "diagonal.csv", settings | {"absolute_channel_error_n": [4, 4, 4]}
    )
    assert uncertain["status"] == "indeterminate"
    acceptance.save(
        DEST / "acceptance.json",
        dict(
            cases=rows,
            capture_fault_controls=faults,
            uncertain_capture_status=uncertain["status"],
            distinct_model_replies=len(ids),
            source_frames=sum(r["images"] for r in rows.values()),
            leased_operations=sum(r["operations"] for r in rows.values()),
            baseline_scoped_pad_bounds_n=scoped.tolist(),
            fresh_scoped_pad_bounds_n=fresh.tolist(),
            fresh_minus_baseline_n=(fresh - scoped).tolist(),
        ),
    )


if __name__ == "__main__":
    run()
