"""Standstill RL sensitivity for the actual slow-decay H-bridge and 1.50-ohm shunt."""

from itertools import product
from math import exp, expm1, log, sqrt


def evolve(current, target, duration, tau):
    """Exact state and integral of i^2 over one constant-voltage interval."""
    difference = current - target
    final = target + difference * exp(-duration / tau)
    energy = (
        target**2 * duration
        + 2 * target * difference * tau * (-expm1(-duration / tau))
        + difference**2 * tau / 2 * (-expm1(-2 * duration / tau))
    )
    return final, energy


def standstill(
    vm, resistance, inductance, shunt, threshold, blank=3.75e-6, switching=50e3
):
    period = 1 / switching
    trip = threshold / shunt
    tau = inductance / (resistance + shunt)
    target = vm / (resistance + shunt)
    current = 0.0
    peak = 0.0
    tail_rms = 0.0
    for _ in range(400):
        if current >= trip:
            crossing = 0.0
        elif target <= trip:
            crossing = period
        else:
            crossing = tau * log((target - current) / (target - trip))
        on = min(period, max(blank, crossing))
        high, on_energy = evolve(current, target, on, tau)
        current, off_energy = evolve(high, 0.0, period - on, inductance / resistance)
        peak = max(peak, high)
        tail_rms = sqrt((on_energy + off_energy) / period)
    return peak, tail_rms


def sweep():
    # 6/0.67=8.96 ohm nominal motor. Survey input range includes winding, leads,
    # choke (0..1.3 ohm DC) and FETs, before adding R26 3.3 ohm +/-1%. Effective L and clock range require measurement.
    rows = []
    for v, r, l, shunt, t, b, f in product(
        (5.76, 6.24),
        (10.267, 15.833),
        (0.0007, 0.0015),
        (1.485, 1.515),
        (0.16, 0.24),
        (3.0e-6, 4.5e-6),
        (45e3, 55e3),
    ):
        peak, rms = standstill(v, r, l, shunt, t, b, f)
        rows.append((peak, rms, [v, r, l, shunt, t, b, f]))
    worst = max(rows, key=lambda row: row[1])
    bare = standstill(6.24, 8.96 + 0.4, 20e-6, 1.485, 0.24)
    assert max(row[0] for row in rows) < 0.200 and worst[1] < 0.1675
    assert bare[0] > 0.30
    return {
        "case_count": len(rows),
        "physical_scope": "Calculated locked-rotor R-L current; no bench validation. Both polarities have symmetric ideal conduction. Shunt blanking and PWM ranges are assumptions around typical values.",
        "corner_order": [
            "drive_V",
            "series_except_shunt_ohm",
            "effective_L_H",
            "shunt_ohm",
            "threshold_V",
            "blank_s",
            "frequency_Hz",
        ],
        "worst_peak_A": max(row[0] for row in rows),
        "worst_RMS_A": worst[1],
        "worst_RMS_inputs": worst[2],
        "bare_unsurveyed_20uH_negative_control_peak_A": bare[0],
        "bare_unsurveyed_20uH_negative_control_RMS_A": bare[1],
    }
