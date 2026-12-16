"""Reopen the microscope PNGs and check the four-knob mission against the held-out bead coordinates."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

import cv2
import numpy as np

from joint_mount_chd25_four_knob_trial import FOCUS_SCAN, STATIONS
from bead_volume import BeadCamera, CENTER, SCALE
from joint_mount_chd25_pickup_rack import DEST, Fitted25
from joint_mount_chd25_mcp import FittedPlant, bearing_bounds
from ollama_decision import receipt
from rack_bead_focus import axial_center, FocusBracketError
from triAct.rotor_reader.dial import AXES
from workcell.microscope_acceptance.acceptance import save


def verify_frames(folder, frames, camera):
    assert [f["seq"] for f in frames] == sorted(set(f["seq"] for f in frames))
    assert len({f["sha256"] for f in frames}) == len(frames)
    for f in frames:
        path = folder / (f["frame_id"] + ".png")
        assert sha256(path.read_bytes()).hexdigest() == f["sha256"]
        im = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        assert im.shape == (48, 48) and im.dtype == np.uint16
        calculated = camera.analyze(im)
        for k in ("spot_signal_dn", "bead_center_px", "peak_dn"):
            np.testing.assert_allclose(calculated[k], f[k], atol=1e-9)


def review_harness_hold(folder, d, camera):
    from joint_mount_chd25_power_spans import DEST as dress, LAYOUT
    from joint_mount_chd25_power_trial import HarnessLayout

    schedule = (dress / "span-schedule.csv").read_bytes()
    assert (
        d["layout"]
        == HarnessLayout.install(LAYOUT, schedule).identity
        != LAYOUT.identity
    )

    assert d["dc_harness_sha256"] == sha256(schedule).hexdigest()
    assert d["disposition"] == "hold" and not d["measurement_pass"] and not d["checks"]
    (move,) = d["moves"]
    assert (
        move["label"] == "transfer"
        and move["lease"]
        and move["id"]
        and move["effect"] == "none"
    )
    assert (
        move["state"] == "failed"
        and not move["error"]["mayHaveActed"]
        and "power cable interference" in move["error"]["message"]
    )
    np.testing.assert_allclose(move["settled_deg"], np.zeros(6), atol=1e-9)
    assert (
        not d["motion_bursts"]
        and d["model_ticks"] == 1  # The endpoint screens its initial held state once.
        and all(a == 0 for a in d["shaft_degrees"].values())
    )
    (first,) = d["observations"]
    last = d["after_refusal"]
    frames = first["frames"] + last["frames"]
    assert len(first["frames"]) == len(last["frames"]) == 3
    verify_frames(folder, frames, camera)
    for knob, axis in AXES.items():
        w = [s for s in d["native_reader_witnesses"] if s["axis"] == axis]
        assert (
            len(w) == 2
            and w[0]["challenge"] != w[1]["challenge"]
            and w[0]["sequence"] < w[1]["sequence"]
        )
        for obs, sample in zip([first, last], w, strict=True):
            assert sample["dial_deg"] == obs["dials"][knob] and {
                a["die"] for a in sample["samples"]
            } == {"top", "bottom"}
        assert abs(first["dials"][knob] - last["dials"][knob]) < 0.6
    assert len(d["decisions"]) == 2 and d["decisions"][0]["action"] == move["station"]
    assert all(
        receipt(r["reply"])["result_id"] == r["result_id"] for r in d["decisions"]
    )
    assert d["decisions"][-1]["action"] == d["agent_disposition"]
    return dict(
        system=d["disposition"],
        agent=d["agent_disposition"],
        station=move["station"],
        operation_id=move["id"],
        effect=move["effect"],
        retry=move["error"]["retry"],
        pngs_verified=len(frames),
        native_witnesses_verified=len(d["native_reader_witnesses"]),
        arm_ticks=d["model_ticks"],
        mission_sha256=sha256((folder / "mission.json").read_bytes()).hexdigest(),
    )


def rounded_evidence(d):
    from joint_mount_chd25_fillet_trial import installation_bytes
    from joint_mount_chd25_power_trial import HarnessLayout
    from joint_mount_chd25_power_spans import LAYOUT

    evidence = d["rounded_harness"]
    can = evidence["schedule"].get("can_harness")
    schedule = installation_bytes(evidence["schedule"]["rows"], can)
    limits = ("jacket_lower_mm", "fixture_lower_mm", "body_envelope_lower_mm")
    if can is not None:
        assert len(can["rows"]) == 5 and len(can["placements"]) == 6
        limits += ("can_hardware_lower_mm", "can_pair_lower_mm")
    assert json.loads(schedule) == evidence["schedule"]
    assert sha256(schedule).hexdigest() == d["dc_harness_sha256"]
    assert (
        d["layout"]
        == HarnessLayout.install(LAYOUT, schedule).identity
        != LAYOUT.identity
    )
    checks = []
    last = np.zeros(6)
    for m, operation in zip(d["moves"], evidence["motions"], strict=True):
        assert m["lease"] and m["id"]
        samples = operation["geometry_samples"]
        np.testing.assert_allclose(last, samples[0]["pose_deg"], atol=1e-6)
        assert len(samples) >= 2 and operation["private_twin_samples"] >= len(samples)
        low = min(r[k] for r in samples for k in limits)
        assert (low > 0) == operation["accepted"] == (m["state"] == "completed")
        if m["state"] == "completed":
            np.testing.assert_allclose(
                m["settled_deg"], samples[-1]["pose_deg"], atol=1e-6
            )
            last = np.array(m["settled_deg"])
        else:
            assert (
                m is d["moves"][-1]
                and m["effect"] == "none"
                and not m["error"]["mayHaveActed"]
            )
            np.testing.assert_allclose(m["settled_deg"], last, atol=1e-6)
        checks.extend(samples)
    return dict(
        assembly=d["layout"],
        motions=len(evidence["motions"]),
        geometry_samples=len(checks),
        private_twin_samples=sum(
            m["private_twin_samples"] for m in evidence["motions"]
        ),
        minimum_clearance_bounds_mm={k: min(r[k] for r in checks) for k in limits},
    )


def rounded_hold(folder, d, camera, screen):
    moves = d["moves"]
    assert (
        moves[-1]["state"] == "failed"
        and d["disposition"] == "hold"
        and not d["measurement_pass"]
    )
    assert all(m["state"] == "completed" for m in moves[:-1])
    assert all(
        receipt(r["reply"])["result_id"] == r["result_id"] for r in d["decisions"]
    )
    assert d["decisions"][-1]["action"] == d["agent_disposition"]
    turns = [m for m in moves[:-1] if m["label"] == "turn"]
    observations = d["observations"] + [d["after_refusal"]]
    assert len(turns) == len(d["motion_bursts"]) == len(observations) - 2
    frames = list(observations[0]["frames"])
    for m, b, o in zip(turns, d["motion_bursts"], observations[1:-1], strict=True):
        assert b["knob"] == m["station"]
        frames.extend(s["frame"] for s in b["observations"])
        frames.extend(o["frames"])
    frames.extend(observations[-1]["frames"])
    verify_frames(folder, frames, camera)
    for knob, axis in AXES.items():
        series = [w for w in d["native_reader_witnesses"] if w["axis"] == axis]
        assert len({w["challenge"] for w in series}) == len(series)
        for w, o in zip(series, observations, strict=True):
            assert w["dial_deg"] == o["dials"][knob] and {
                s["die"] for s in w["samples"]
            } == {"top", "bottom"}
        assert (
            abs(observations[-1]["dials"][knob] - observations[-2]["dials"][knob]) < 0.6
        )
    return dict(
        system=d["disposition"],
        agent=d["agent_disposition"],
        effect=moves[-1]["effect"],
        completed=len(moves) - 1,
        refused=moves[-1]["label"],
        pngs_verified=len(frames),
        native_witnesses_verified=len(d["native_reader_witnesses"]),
        rounded_harness=screen,
        mission_sha256=sha256((folder / "mission.json").read_bytes()).hexdigest(),
    )


def review(folder):
    mission_file = folder / "mission.json"
    d = json.loads(mission_file.read_bytes())
    camera = BeadCamera(field=d["field"])
    assert camera.spec.sha == d["volume_sha256"]
    cable_screen = rounded_evidence(d) if "rounded_harness" in d else None
    if cable_screen and d.get("after_refusal"):
        return rounded_hold(folder, d, camera, cable_screen)
    if "dc_harness_sha256" in d and d.get("after_refusal") and len(d["moves"]) == 1:
        return review_harness_hold(folder, d, camera)
    moves = d["moves"]
    assert (
        moves[-1]["label"] == "park" and np.max(np.abs(moves[-1]["settled_deg"])) < 0.08
    )
    assert all(m["state"] == "completed" and m["lease"] and m["id"] for m in moves)
    assert len(set(m["id"] for m in moves)) == len(moves)
    observations = d["observations"]
    turns = [m for m in moves if m["label"] == "turn"]
    assert (
        len(observations) == 2 + len(turns)
        and observations[0]["label"] == "initial"
        and observations[-1]["label"] == "parked"
    )
    assert all(
        m["station"] + "-stroke" == o["label"]
        for m, o in zip(turns, observations[1:-1], strict=True)
    )
    assert d["decisions"] and all(
        receipt(row["reply"])["result_id"] == row["result_id"] for row in d["decisions"]
    )
    assert d["decisions"][-1]["action"] == d["agent_disposition"]
    groups = [observations[0]["frames"]]
    for m, burst, obs in zip(
        turns, d["motion_bursts"], observations[1:-1], strict=True
    ):
        assert burst["knob"] == m["station"]
        samples = burst["observations"]
        indices = [s["wrist_sample"] for s in samples]
        assert (
            len(samples) == 8
            and indices == sorted(set(indices))
            and indices[-1] < m["ticks"]
        )
        groups.extend(([s["frame"] for s in samples], obs["frames"]))
    groups.append(observations[-1]["frames"])
    frames = [f for g in groups for f in g]
    verify_frames(folder, frames, camera)
    for obs in observations:
        np.testing.assert_allclose(
            obs["center_px"],
            np.median([f["bead_center_px"] for f in obs["frames"]], axis=0),
        )
        assert obs["signal_dn"] == np.median(
            [f["spot_signal_dn"] for f in obs["frames"]]
        )
    for knob, axis in AXES.items():
        ws = [w for w in d["native_reader_witnesses"] if w["axis"] == axis]
        assert len(ws) == len(observations) == len(set(w["challenge"] for w in ws))
        assert len(set(w["reader_boot"] for w in ws)) == 1
        assert [w["sequence"] for w in ws] == sorted(set(w["sequence"] for w in ws))
        for w, o in zip(ws, observations, strict=True):
            assert abs(w["dial_deg"] - o["dials"][knob]) < 1e-8
            assert (
                w["received_monotonic_ns"]
                <= w["used_monotonic_ns"]
                <= w["valid_until_monotonic_ns"]
            )
            assert {s["die"] for s in w["samples"]} == {"top", "bottom"}
    before = observations[0]
    check = {}
    focus = []
    midpoints = {r["second_frames"][0]: r for r in d.get("stage_midpoints", [])}
    assert len(midpoints) == len(d.get("stage_midpoints", []))
    used = set()
    for step, (m, o) in enumerate(zip(turns, observations[1:-1], strict=True)):
        k = m["station"]
        for other in STATIONS.keys() - {k}:
            assert abs(o["dials"][other] - before["dials"][other]) < 0.6
        if k == "focus":
            focus.append(o)
        else:
            if k == "light":
                goal = before["dials"][k] + 50 * np.log2(1.25)
                optical = abs(o["signal_dn"] / before["signal_dn"] - 1.25) < 0.07
            else:
                xy = ("stage_x", "stage_y").index(k)
                goal = (
                    before["dials"][k] + (before["center_px"][xy] - CENTER) / SCALE[xy]
                )
                previous_id = before["frames"][0]["frame_id"]
                if previous_id in midpoints:
                    event = midpoints[previous_id]
                    assert d.get("allow_stage_midpoints") and step >= 1
                    assert turns[step-1]["station"] == event["axis"] == k
                    earlier = observations[step-1]
                    assert event["first_frames"] == [f["frame_id"] for f in earlier["frames"]]
                    assert event["second_frames"] == [f["frame_id"] for f in before["frames"]]
                    assert (earlier["center_px"][xy]-CENTER) * (before["center_px"][xy]-CENTER) < 0
                    assert abs(before["center_px"][xy]-CENTER) >= 1.2
                    expected = earlier["dials"][k] + (earlier["center_px"][xy]-CENTER) / SCALE[xy]
                    assert abs(before["dials"][k]-expected) < 1.5
                    assert all(min(x, y, 47-x, 47-y) >= 3 for x,y in (f["bead_center_px"] for f in before["frames"]))
                    goal = (earlier["dials"][k] + before["dials"][k])/2
                    assert event["goal_deg"] == goal and event["max_joint_deg"] + 0.08 <= 65
                    used.add(previous_id)
                optical = abs(o["center_px"][xy] - CENTER) < 1.2
            ok = abs(o["dials"][k] - goal) < 1.5 and optical
            if k in check and before["frames"][0]["frame_id"] not in used:
                assert check[k], "A failed stage stroke was repeated without a measured crossing"
            check[k] = bool(ok)
        before = o
    assert used == set(midpoints)
    for k, valid in check.items():
        recorded = d["checks"][k]
        assert valid == bool(recorded["reader_in_tolerance"] and recorded["optical_response"])
    last = observations[-1]
    # Reconstruct the last intentional setting separately for each dial from
    # the challenged reader samples and the commanded station sequence.
    references = {}
    for station in STATIONS:
        index = max(
            (i for i, move in enumerate(turns, start=1) if move["station"] == station),
            default=0,
        )
        references[station] = observations[index]["dials"][station]
    park_delta = {k: last["dials"][k] - v for k, v in references.items()}
    retained = all(abs(value) < 0.6 for value in park_delta.values())
    if "parked_reader_check" in d:
        recorded = d["parked_reader_check"]
        assert recorded == dict(
            reference_deg=references,
            delta_deg=park_delta,
            window_deg=0.6,
            within_window=retained,
        )
    if "park_reader_slip" in d:
        station = d["park_reader_slip"]["station"]
        assert abs(park_delta[station] - d["park_reader_slip"]["offset_deg"]) < 0.6
        assert all(abs(v) < 0.6 for k, v in park_delta.items() if k != station)
        assert not retained and not d["measurement_pass"] and d["disposition"] == "hold"
    axis_error = None
    missed = next(
        (
            i
            for i, (obs, requested) in enumerate(zip(focus, FOCUS_SCAN))
            if abs(obs["dials"]["focus"] - requested) >= 1.5
        ),
        None,
    )
    if missed is not None:
        assert len(focus) == missed + 1 and "focus_fit" not in d
        assert d["disposition"] == "hold" and not d["checks"]["focus"]["bracketed"]
        check["focus"] = False
    elif focus:
        assert len(focus) >= len(FOCUS_SCAN)
        bracket = focus[: len(FOCUS_SCAN)]
        assert all(
            abs(o["dials"]["focus"] - goal) < 1.5
            for o, goal in zip(bracket, FOCUS_SCAN)
        )
        refinement = d.get("focus_refinement", {}).get("goals_deg", [])
        extended = focus[len(FOCUS_SCAN) : len(FOCUS_SCAN) + len(refinement)]
        assert len(extended) == len(refinement) and all(
            abs(o["dials"]["focus"] - g) < 1.5 for o, g in zip(extended, refinement)
        )
        if refinement:
            peak = int(np.argmax([o["signal_dn"] for o in bracket]))
            other = max(
                [j for j in (peak - 1, peak + 1) if 0 <= j < len(bracket)],
                key=lambda j: bracket[j]["signal_dn"],
            )
            lo, hi = sorted(
                (bracket[peak]["dials"]["focus"], bracket[other]["dials"]["focus"])
            )
            np.testing.assert_allclose(refinement, np.linspace(lo, hi, 4)[1:-1])
        if "focus_extension" in d:
            e = d["focus_extension"]
            goal = e["goal_deg"]
            reserved = (
                e["max_neutral_wrist_deg"] + goal + e["centered_half_play_deg"]
                if goal > 0
                else e["min_neutral_wrist_deg"] + goal - e["centered_half_play_deg"]
            )
            assert (
                abs(
                    abs(reserved)
                    - (e["maximum_joint_deg"] - e["readback_allowance_deg"])
                )
                < 1e-6
            )
            extra = focus[len(FOCUS_SCAN) + len(refinement)]
            assert abs(extra["dials"]["focus"] - goal) < 1.5
            extended.append(extra)
        bracket = sorted(bracket + extended, key=lambda o: o["dials"]["focus"])
        try:
            fit = axial_center(
                [o["dials"]["focus"] for o in bracket],
                [o["signal_dn"] for o in bracket],
            )
        except FocusBracketError:
            assert "focus_fit" not in d and len(focus) == len(bracket) + int(
                "focus_restored" in d
            )
            if "focus_restored" in d:
                assert (
                    d["focus_restored"]
                    and abs(last["dials"]["focus"] - observations[0]["dials"]["focus"])
                    < 1.5
                )
            check["focus"] = False
        else:
            np.testing.assert_allclose(fit["center_deg"], d["focus_fit"]["center_deg"])
            goal = fit["center_deg"]
            fitted_observation = focus[len(bracket)]
            confirmed = fitted_observation
            if "focus_revisit" in d:
                event = d["focus_revisit"]
                best = max(bracket, key=lambda o: o["signal_dn"])
                assert d["optical_sequence"] == "focus-before-centering"
                assert len(focus) == len(bracket) + 2 and best not in (bracket[0], bracket[-1])
                assert abs(fitted_observation["dials"]["focus"] - goal) < 1.5
                assert fitted_observation["signal_dn"] < 0.95 * best["signal_dn"]
                assert event["source_frames"] == [f["frame_id"] for f in best["frames"]]
                assert event["fitted_frames"] == [f["frame_id"] for f in fitted_observation["frames"]]
                goal = best["dials"]["focus"]
                assert event["measured_goal_deg"] == goal and event["max_planned_joint_deg"] + 0.08 <= 65
                confirmed = focus[-1]
            else:
                assert len(focus) == len(bracket) + 1
            assert d["checks"]["focus"]["reader_in_tolerance"] == (abs(confirmed["dials"]["focus"] - goal) < 1.5)
            assert d["checks"]["focus"]["retained_peak"] == (confirmed["signal_dn"] >= 0.95 * max(o["signal_dn"] for o in bracket))
            axis_error = abs(last["dials"]["focus"] - goal)
            check["focus"] = bool(
                axis_error < 1.5
                and last["signal_dn"] >= 0.95 * max(o["signal_dn"] for o in bracket)
            )
    ref = json.loads((camera.spec.folder / "source.json").read_bytes())[
        "reference_center_xyz"
    ]
    target_review = None
    reference_dials = last["dials"]
    if "magnetic_fixture" in d:
        from chd_reader_target_native import review_target

        target_review = review_target(d)
        reference_dials = target_review["parked_simulated_shaft_deg"]
    actual = camera.spec.home + SCALE * np.array(
        [reference_dials[k] for k in ("stage_x", "stage_y", "focus")]
    )
    error_vox = actual - ref
    ref_ok = bool(np.linalg.norm(error_vox[:2]) <= 1.5 and abs(error_vox[2]) <= 1.25)
    image_center_error = float(np.linalg.norm(np.array(last["center_px"]) - CENTER))
    independent_pass = (
        set(check) == set(STATIONS)
        and all(check.values())
        and retained
        and ref_ok
        and image_center_error <= 1.5
    )
    if d["disposition"] == "verified":
        assert independent_pass and d["agent_disposition"] == "verified"
    if d.get("disconnected_focus"):
        assert d["disposition"] == "hold" and not check["focus"] and d["focus_restored"]
        assert (
            len(focus) >= len(FOCUS_SCAN)
            and np.ptp([o["signal_dn"] for o in focus]) < 8
        )
    if d["jam"]:
        assert (
            d["disposition"] == "hold"
            and not check[d["jam"]]
            and turns[-1]["station"] == d["jam"]
        )
    load_model = FittedPlant(Fitted25.read(DEST / "assembly.json"))
    load_samples = []
    for m in moves:
        pose = load_model.state(m["settled_deg"])
        bending, force = bearing_bounds(load_model, pose)
        load_samples.append(
            [max(load_model.holding_demands(pose, 0)), max(bending), max(force)]
        )
    maxima = np.max(load_samples, axis=0)
    assert np.all(maxima <= [63, 100, 1000])
    return dict(
        field=d["field"],
        **({"rounded_harness": cable_screen} if cable_screen else {}),
        **({"magnetic_fixture": target_review} if target_review else {}),
        settled_load_screen=dict(
            poses=len(moves),
            max_joint_holding_nm=maxima[0],
            max_bearing_moment_nm=maxima[1],
            max_bearing_force_n=maxima[2],
        ),
        jam=d["jam"],
        disconnected_focus=d.get("disconnected_focus", False),
        agent=d["agent_disposition"],
        system=d["disposition"],
        independent_pass=bool(independent_pass),
        **(
            dict(parked_reader_delta_deg=park_delta, parked_readers_retained=retained)
            if "parked_reader_check" in d
            else {}
        ),
        station_checks=check,
        reference_xyz=ref,
        final_stage_xyz=actual.tolist(),
        error_um=(error_vox * camera.spacing_um).tolist(),
        final_center_error_px=image_center_error,
        focus_curve_setpoint_error_deg=(
            abs(last["dials"]["focus"] - d["focus_fit"]["center_deg"]) if "focus_fit" in d else None
        ),
        selected_focus_setpoint_error_deg=axis_error,
        fitted_focus_deg=d.get("focus_fit", {}).get("center_deg"),
        parked_dials_deg=last["dials"],
        leased_moves=len(moves),
        model_ticks=d["model_ticks"],
        provider_decisions=len(d["decisions"]),
        transmitted_strokes=len(turns),
        png_count=len(frames),
        native_witness_count=len(d["native_reader_witnesses"]),
        mission_sha256=sha256(mission_file.read_bytes()).hexdigest(),
    )


def campaign(root):
    from matplotlib import pyplot as plt

    cases = [p for p in sorted(root.iterdir()) if (p / "mission.json").is_file()]
    result = {p.name: review(p) for p in cases}
    for path in cases:
        save(path / "review.json", result[path.name])
    fig, axes = plt.subplots(
        len(cases),
        3,
        figsize=(9.4, 2.15 * len(cases) + 0.8),
        gridspec_kw={"width_ratios": [1, 1, 2.3]},
    )
    fig.suptitle("Four-knob microscope mission", fontsize=18)
    for ax, title in zip(
        axes[0], ("Initial field", "After parking", "Measured autofocus sweep")
    ):
        ax.set_title(title, fontsize=11)
    for folder, row in zip(cases, axes, strict=True):
        mission = json.loads((folder / "mission.json").read_bytes())
        observations = mission["observations"]
        name = mission["field"]
        if mission["jam"]:
            name += " / " + mission["jam"].replace("_", " ") + " jam"
        if mission.get("disconnected_focus"):
            name += " / lens disconnected"
        row[0].set_ylabel(name, fontsize=10)
        for ax, obs in zip(row[:2], (observations[0], observations[-1]), strict=True):
            f = obs["frames"][1]
            pixels = cv2.imread(
                str(folder / (f["frame_id"] + ".png")), cv2.IMREAD_UNCHANGED
            )
            ax.imshow(pixels, vmin=0, vmax=2100, cmap="gray", interpolation="nearest")
            ax.axhline(CENTER, color="#37c1aa", lw=0.45, alpha=0.7)
            ax.axvline(CENTER, color="#37c1aa", lw=0.45, alpha=0.7)
            ax.set_xticks([])
            ax.set_yticks([])
        ax = row[2]
        samples = [o for o in observations if o["label"] == "focus-stroke"]
        if samples:
            bracket = sorted(
                samples[
                    : len(FOCUS_SCAN)
                    + len(mission.get("focus_refinement", {}).get("goals_deg", []))
                    + int("focus_extension" in mission)
                ],
                key=lambda o: o["dials"]["focus"],
            )
            ax.plot(
                [o["dials"]["focus"] for o in bracket],
                [o["signal_dn"] for o in bracket],
                "o-",
                color="#126a83",
                ms=4,
            )
            if mission.get("focus_fit"):
                ax.scatter(
                    [samples[-1]["dials"]["focus"]],
                    [samples[-1]["signal_dn"]],
                    marker="x",
                    s=70,
                    color="#b53a24",
                    label="Final setting",
                    zorder=3,
                )
                ax.legend(frameon=False, fontsize=8, loc="lower center")
            else:
                ax.text(
                    0.04, 0.91, "Peak unresolved", transform=ax.transAxes, fontsize=9
                )
            ax.set_ylabel("Spot signal (DN)", fontsize=9)
            ax.grid(axis="y", alpha=0.2)
            ax.set_xlim(-50, 50)
            ax.tick_params(labelsize=8)
        else:
            ax.axis("off")
            ax.text(0.08, 0.5, "Held before focus scan", transform=ax.transAxes)
    for row in reversed(axes):
        if row[2].axison:
            row[2].set_xlabel("Downstream focus dial (degrees)")
            break
    fig.tight_layout(rect=(0.015, 0.01, 0.98, 0.955))
    fig.savefig(root / "mission-results.png", dpi=155)
    plt.close(fig)
    save(root / "campaign.json", result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--campaign", action="store_true")
    args = parser.parse_args()
    if args.campaign:
        campaign(args.folder)
    else:
        save(args.folder / "review.json", review(args.folder))
