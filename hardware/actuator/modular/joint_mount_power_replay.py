"""Reintegrate the three powered pickup receipts and challenge a failed holding brake."""

import numpy as np
from joint_mount_power_trial import OUT, BUILD, read, save
from joint_mount_loaded_stop import LoadedPickup
from kit import Layout
from rack_power import Supply, solve
from rack_stop import disposition


def audit():
    layout = Layout.read(BUILD / "layout.json")
    pin = (BUILD / "depth-check/commissioning/enrollment-pin.txt").read_text().strip()
    results = {}
    for name in ("candidate", "missing_J2_reserve", "lost_readback"):
        d = read(OUT / name / "result.json")
        assert d["enrollment"] == pin
        plant = LoadedPickup(layout, d["applied_load"])
        raw = d["integration"]
        q, v = raw["start_deg"], raw["velocity_deg_s"]
        settings = d["settings"].copy()
        supply = Supply(**settings.pop("pickup_supply"))
        run = solve(plant, q, v, settings, supply)
        old = raw["result"]
        for k in ("final_position_deg", "final_velocity_deg_s"):
            np.testing.assert_allclose(run[k], old[k], atol=1e-7, rtol=0)
        power = run["electrical_reserve"]
        np.testing.assert_allclose(
            power["required_motor_j"],
            old["electrical_reserve"]["required_motor_j"],
            atol=1e-9,
        )
        assert (
            power["first_failure"]
            == d["observation"]["electrical_reserve"]["first_failure"]
        )
        transfer = run["retained_drive"]["release_reason"]
        assert transfer == d["observation"]["drive_transfer"]
        receipt = d["stop"]["stops"][0]
        decision = disposition(
            d["decision"],
            receipt,
            d["terminal_operation"],
            d["phase"],
            d["observation"],
        )
        assert decision == d["disposition"]
        if name == "candidate":
            assert (
                power["verified"]
                and decision == "record standstill"
                and receipt["outcome"] == "confirmed"
            )
            assert d["refused_retry"] is None
        else:
            assert (
                not power["verified"]
                and decision == "require reconciliation"
                and receipt["outcome"] == "failed"
            )
            assert (
                d["refused_retry"]["effect"] == "none"
                and d["refused_retry"]["state"] == "failed"
            )
            assert transfer == (
                "brakes-confirmed" if name == "lost_readback" else "supply-exhausted"
            )
        results[name] = dict(
            proposal=d["decision"],
            disposition=decision,
            transfer=transfer,
            failure=power["first_failure"],
            receipt=receipt["outcome"],
        )
        if name == "missing_J2_reserve":
            refinement = []
            for step in (0.002, 0.001, 0.0005):
                fine = solve(plant, q, v, dict(settings, step_s=step), supply)
                refinement.append(
                    dict(
                        step_s=step,
                        fault_s=fine["electrical_reserve"]["supply_dropout_s"],
                        final_position_deg=fine["final_position_deg"],
                    )
                )
            assert np.ptp([row["fault_s"] for row in refinement]) <= 0.002
            results[name]["time_refinement"] = refinement
        if name == "candidate":
            fault = solve(
                plant,
                q,
                v,
                dict(
                    settings, horizon_s=1.05, brake_available=[True, False, True, True]
                ),
                supply,
            )
            budget = fault["electrical_reserve"]
            assert not budget["verified"] and budget["supply_dropout_s"] < 0.85
            assert fault["retained_drive"]["release_reason"] == "supply-exhausted"
            results["J2_brake_unavailable"] = dict(
                reference_off_s=budget["motor_off_s"],
                reference_energy_j=budget["required_motor_j"],
                supply_dropout=budget["first_failure"],
                actual_off_s=fault["retained_drive"]["motor_off_s"],
                reference_witness_end_s=budget["witness_end_s"],
                actual_final_velocity_deg_s=fault["final_velocity_deg_s"],
            )
    save(OUT / "receipt-replay.json", results)


def audit_powered_position():
    from power_cut import simulate
    from twin import DT

    folder = OUT / "powered-readback"
    layout = Layout.read(BUILD / "layout.json")
    rows = {}
    for name in ("candidate", "missing_J2_reserve", "lost_readback"):
        record = read(folder / name / "result.json")
        raw = record["integration"]
        request = record["settings"].copy()
        supply = Supply(**request.pop("pickup_supply"))
        plant = LoadedPickup(layout, record["applied_load"])
        # Independently replay the physical cutoff reported by the drive with the
        # base mechanical solver. Check the actual position tick in the receipt.
        result = raw["result"]
        drive = result["retained_drive"]
        if drive["release_reason"] == "supply-exhausted":
            request["retained_drive"] = dict(
                request["retained_drive"], power_available_s=drive["motor_off_s"]
            )
        samples = []

        def tick(q, v, a, effort):
            samples.append((np.degrees(q), np.degrees(v)))

        sim = simulate(
            plant, raw["start_deg"], raw["velocity_deg_s"], **request, observe_step=tick
        )
        samples.append((sim["final_position_deg"], sim["final_velocity_deg_s"]))
        obs = record["observation"]["powered_position"]
        budget = result["electrical_reserve"]
        assert (
            abs(
                max(0.0, min(supply.monitor_window_s, 0.430) - supply.prior_s)
                - budget["readback_loss_s"]
            )
            < 1e-9
        )
        allowed = [
            i
            for i in range(len(samples))
            if i * DT <= budget["witness_end_s"] + 1e-10
            and i * DT < budget["readback_loss_s"] - 1e-10
        ]
        assert len(allowed) == obs["samples"] and obs["last_s"] == allowed[-1] * DT
        np.testing.assert_allclose(
            samples[allowed[-1]][0], record["reported_position_deg"], atol=1e-8, rtol=0
        )
        np.testing.assert_allclose(
            obs["last_deg"], record["reported_position_deg"], atol=1e-10, rtol=0
        )
        if name == "candidate":
            assert obs["rest_observed"] and record["disposition"] == "record standstill"
            speeds = [
                max(abs(np.array(samples[k][1])))
                for k in allowed
                if k * DT >= budget["witness_end_s"] - 0.100 - 1e-10
            ]
            assert len(speeds) >= 51 and max(speeds) <= 0.1
        else:
            assert (
                record["phase"] == "fault"
                and record["refused_retry"]["effect"] == "none"
            )
            assert record["disposition"] == "require reconciliation"
        if name == "lost_readback":
            assert np.isclose(obs["last_s"], 0.238) and not obs["rest_observed"]
        rows[name] = dict(
            last_powered_s=obs["last_s"],
            powered_samples=obs["samples"],
            rest_observed=obs["rest_observed"],
            receipt=record["stop"]["stops"][0]["outcome"],
            model_proposal=record["decision"],
            disposition=record["disposition"],
        )
    save(folder / "acceptance.json", rows)


if __name__ == "__main__":
    audit()
    audit_powered_position()
