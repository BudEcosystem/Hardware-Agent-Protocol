"""Rebuild controller, fixture and model receipts for the pickup brake-fault campaign."""

from collections import Counter
import numpy as np

from joint_mount_brake_faults import OUT, BUILD, RUNS, cases, read, save
from joint_mount_coupon_load import COUPON, CouponLayout
from joint_mount_loaded_stop import LoadedPickup
from kit import Layout
from power_cut import simulate
from rack_power import Supply, solve
from assembly_scan.scan_motion.carriage_camera_audit import inference_trace, microscope
from twin import DT


def stop_receipts():
    enrolled = (
        (BUILD / "depth-check/commissioning/enrollment-pin.txt").read_text().strip()
    )
    layout = Layout.read(BUILD / "layout.json")
    reports = {}
    for name in (
        "live-J1",
        "live-J4",
        "powered-live-J1",
        "powered-live-J4",
        "powered-healthy",
    ):
        r = read(OUT / name / "result.json")
        assert r["enrollment"] == enrolled
        params = r["settings"].copy()
        supply = Supply(**params.pop("pickup_supply"))
        plant = LoadedPickup(layout, r["applied_load"])
        replay = r["integration"]
        run = solve(
            plant, replay["start_deg"], replay["velocity_deg_s"], params, supply
        )
        obs = r["observation"]
        power = run["electrical_reserve"]
        actual = run["retained_drive"]
        assert obs["electrical_reserve"]["first_failure"] == power["first_failure"]
        # Replay the actual drive cutoff with the mechanical integrator alone
        # and read the last powered encoder sample from that second trajectory.
        if actual["release_reason"] == "supply-exhausted":
            params["retained_drive"] = dict(
                params["retained_drive"], power_available_s=actual["motor_off_s"]
            )
        samples = []

        def tick(q, v, a, effort):
            samples.append(np.degrees(q))

        raw = simulate(
            plant,
            replay["start_deg"],
            replay["velocity_deg_s"],
            **params,
            observe_step=tick,
        )
        np.testing.assert_allclose(
            raw["final_position_deg"],
            replay["result"]["final_position_deg"],
            atol=1e-7,
            rtol=0,
        )
        k = round(obs["powered_position"]["last_s"] / DT)
        np.testing.assert_allclose(
            samples[k], r["reported_position_deg"], atol=1e-7, rtol=0
        )
        geometry = replay["result"]["pickup_stop_path"]["first_failure"]
        if name.startswith("powered"):
            assert obs["geometry_samples"] == k + 1
            assert obs["first_failure"] is None
        healthy = name == "powered-healthy"
        receipt = r["stop"]["stops"][0]
        assert receipt["outcome"] == ("confirmed" if healthy else "failed")
        assert r["terminal_operation"]["leaseId"] in receipt["revokedLeases"]
        if not healthy:
            assert r["disposition"] == "require reconciliation"
            assert (
                r["refused_retry"]["state"] == "failed"
                and r["refused_retry"]["effect"] == "none"
            )
        else:
            assert (
                r["disposition"] == "record standstill"
                and obs["powered_position"]["rest_observed"]
            )
        reports[name] = dict(
            model=r["model"],
            proposed=r["decision"],
            disposition=r["disposition"],
            receipt=receipt["outcome"],
            last_powered_s=k * DT,
            transfer=actual["release_reason"],
            offline_geometry_failure_s=geometry and geometry["time_s"],
            published_geometry_failure_s=obs["first_failure"]
            and obs["first_failure"]["time_s"],
        )
    return reports


def audit():
    reports = stop_receipts()
    trace = read(OUT / "orientation.json")
    assert (
        sum(v["samples"] for name, v in trace.items() if name != "six-axis") == 303127
    )
    data = read(OUT / "acceptance.json")
    assert sum(r["trials"] for r in data.values()) == 1232
    stops = []
    mass_layout = CouponLayout.read(COUPON / "layout.json")
    assert mass_layout.identity != Layout.read(BUILD / "layout.json").identity
    for label, names in RUNS.items():
        for case in names:
            _, _, nom, _, source = cases(label, case)
            doc = read(COUPON / f"stops-{label}-{case}.json")
            assert doc["layout"] == mass_layout.identity and doc["episode"] == source
            assert [(r["operation"], r["accel_deg_s2"]) for r in doc["rows"]] == [
                (m["operation"], a) for m in nom["moves"] for a in (160, 180)
            ]
            stops.extend(doc["rows"])
    stop_summary = {}
    for rate in (160, 180):
        subset = [s for s in stops if s["accel_deg_s2"] == rate]
        stop_summary[rate] = dict(
            stops=len(subset),
            saturated=sum(s["saturation_s"] > 0 for s in subset),
            peak_motor_nm=max(s["peak_motor_nm"] for s in subset),
            power_failures=sum(s["failure"] is not None for s in subset),
            peak_axis_j=max(max(s["required_motor_j"]) for s in subset),
        )
    grouped = {}
    for flavor in ("base", "fine", "coupon", "coupon-120", "coupon-120-4ms"):
        examples = []
        for axis in range(1, 5):
            examples.extend(read(OUT / f"transfer-{flavor}-J{axis}.json"))
        for variant, dt in sorted({(s["variant"], s["step_s"]) for s in examples}):
            group = [
                s for s in examples if (s["variant"], s["step_s"]) == (variant, dt)
            ]
            assert (
                len(group) == 16
                and len({(s["case"], s["joint"], s["sign"]) for s in group}) == 16
            )
            if flavor == "coupon-120-4ms":
                assert all(
                    s["control_period_s"] == 0.004
                    and s["powered_intermediate_ticks_checked"] > 0
                    for s in group
                )
            grouped[f"{flavor}/{variant}/{dt}"] = dict(
                tests=len(group),
                transfer=dict(Counter(s["transfer"] for s in group)),
                geometry_violations=sum(
                    s["geometry_failure"] is not None for s in group
                ),
                electrical_refusals=sum(
                    s["electrical_failure"] is not None for s in group
                ),
                terminal_rest_missing=sum(s["settled_from_s"] is None for s in group),
                last_motor_off_s=max(s["off_s"] for s in group),
            )
    hold = read(OUT / "uncommissioned-coupon/result.json")
    assert (
        inference_trace(hold["trace"], hold["model"])
        and hold["passed"]
        and hold["arm_moves"][0]["effect"] == "none"
    )
    assert (
        hold["before"]["value"] == hold["after"]["value"]
        and hold["initial_dials"] == hold["final_dials"]
    )
    baseline = BUILD / "depth-check/commissioning"
    optical = microscope(
        OUT / "microscope/bead",
        (baseline / "enrollment-pin.txt").read_text().strip(),
        read(baseline / "acquisition/fixture.json")["stations"],
        recorded=True,
    )
    assert optical == read(OUT / "microscope/acceptance.json")
    save(
        OUT / "system-audit.json",
        dict(
            geometry_violations=sum(r["geometry_violations"] for r in data.values()),
            stop_receipts=reports,
            coupon_primary_stop=stop_summary,
            secondary_comparison=grouped,
            held_reason=hold["installation_evidence"]["reason"],
            microscope=optical,
        ),
    )


if __name__ == "__main__":
    audit()
