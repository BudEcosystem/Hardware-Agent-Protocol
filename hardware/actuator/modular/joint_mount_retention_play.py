"""Measure the first fixture violation as a single seated pickup joint takes up play."""

import argparse

import mujoco
import numpy as np

from joint_mount_brake_faults import OUT, BUILD, RUNS, cases, read, save, guarded_rack

CAP_DEG = 1.5
STEP_DEG = 0.025


def run(label, case):
    src, episode, _, layout, digest = cases(label, case)
    rack = guarded_rack(
        BUILD / "scanner-route/scene.npz", src.parents[1] / "acquisition"
    )(layout)
    d, static = mujoco.MjData(rack.model), mujoco.MjData(rack.model)
    origins = read(OUT / f"{label}-{case}-J1.json")["rows"][::2]
    rows = []
    for cmd, m in zip(episode["arm_moves"], origins, strict=True):
        assert m["operation"] == cmd["operation_id"]
        phase, _, knob = cmd["phase"].partition(" ")
        if phase in ("insert", "withdraw"):
            rack.arbor_roll[knob] = cmd["target"][-1]
        token = rack.driving.set(knob if phase == "turn" else None)
        origin = np.radians(m["reference_deg"])
        try:
            for j in range(4):
                for sign in (-1, 1):

                    def reject(angle):
                        d.qpos[:] = origin
                        d.qpos[j] += sign * np.radians(angle)
                        # Independent static check at each pose.
                        rack.previous = None
                        mujoco.mj_forward(rack.model, d)
                        try:
                            rack.screen(d, static)
                        except ValueError as e:
                            return str(e)

                    if reject(0) is not None:
                        raise ValueError(
                            "reference stop pose already outside installation"
                        )
                    low, high = 0.0, None
                    reason = None
                    for k in range(1, round(CAP_DEG / STEP_DEG) + 1):
                        probe = k * STEP_DEG
                        reason = reject(probe)
                        if reason is not None:
                            high = probe
                            break
                        low = probe
                    if high is not None:
                        while high - low > 0.0001:
                            mid = (low + high) * 0.5
                            if reject(mid) is not None:
                                high = mid
                            else:
                                low = mid
                        reason = reject(high)
                        assert reason is not None and reject(low) is None
                    rows.append(
                        dict(
                            operation=m["operation"],
                            phase=m["phase"],
                            joint=j + 1,
                            sign=sign,
                            last_passing_deg=low,
                            first_rejected_deg=high,
                            failure=reason,
                        )
                    )
        finally:
            rack.driving.reset(token)
    save(OUT / f"play-{label}-{case}.json", dict(episode=digest, rows=rows))


def audit():
    rows = []
    for label, names in RUNS.items():
        for case in names:
            _, _, nom, _, digest = cases(label, case)
            f = read(OUT / f"play-{label}-{case}.json")
            assert f["episode"] == digest and len(f["rows"]) == 8 * len(nom["moves"])
            rows.extend(f["rows"])
    fit = read(
        BUILD.parents[1]
        / "workcell/inspection_carrier/retainer/verification/drive-fit.json"
    )
    reversal = 2 * fit["max_half_angle_deg"]
    report = {}
    for joint in range(1, 5):
        data = [r for r in rows if r["joint"] == joint]
        report[f"J{joint}"] = dict(
            samples=len(data),
            tested_to_cap=sum(r["first_rejected_deg"] is None for r in data),
            first_hit_inside_reversal=sum(
                r["first_rejected_deg"] is not None
                and r["first_rejected_deg"] <= reversal
                for r in data
            ),
            tightest=min(data, key=lambda r: r["last_passing_deg"]),
        )
    save(
        OUT / "play.json",
        dict(
            probe_step_deg=STEP_DEG,
            search_cap_deg=CAP_DEG,
            reference_reversal_deg=reversal,
            joints=report,
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label", choices=[*RUNS, "audit"])
    p.add_argument("case", nargs="?")
    a = p.parse_args()
    if a.label == "audit":
        audit()
    elif a.case in RUNS[a.label]:
        run(a.label, a.case)
    else:
        p.error("unknown episode")
