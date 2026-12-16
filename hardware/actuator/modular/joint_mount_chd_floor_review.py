"""Screen candidate installations and verify the load witness by force equilibrium."""

from itertools import product
import csv
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from joint_mount_chd_floor_support import FloorStudy, OUT, G, compare_weighing
from joint_mount_chd_layout import digest


def verify_floor(row):
    # Independent force-equilibrium solve in floor coordinates with the minimum
    # norm (equal normal springs and equal horizontal stiffness) distribution.
    points = np.asarray(row["feet_xy_m"])
    n = len(points)
    z = np.zeros(n)
    xy = np.column_stack((points, z))
    mapping = np.zeros((6, n * 3))
    for i, point in enumerate(xy):
        mapping[:3, i * 3 : i * 3 + 3] = np.eye(3)
        mapping[3:, i * 3 : i * 3 + 3] = np.cross(point, np.eye(3)).T
    witness = row["no_slip"]["attainable_witness"]
    mass = witness["positive_mass_kg"]
    force = np.array([0.0, 0.0, -G * mass])
    w = (
        np.array(witness["applied_floor_wrench"])
        + np.r_[force, np.cross([*row["bench_cg_xy_m"], 0], force)]
    )
    reactions = np.linalg.lstsq(mapping, -w, rcond=None)[0].reshape(n, 3)
    j = row["no_slip"]["support"]
    pattern = np.sign(points[:, 0] * points[:, 1])
    reactions[:, 2] -= row["foot_error_n"] * pattern * pattern[j]
    np.testing.assert_allclose(mapping @ reactions.ravel(), -w, rtol=0, atol=1e-8)
    if mass > 0:
        assert (
            abs(np.linalg.norm(reactions[j, :2]) - row["friction"] * reactions[j, 2])
            < 1e-7
        )
    return reactions.tolist()


def main():
    study = FloorStudy()
    OUT.mkdir(exist_ok=True)
    rows = []
    for label, half, root, cg, mu, f, uneven in [
        ("Compact, centered", [0.30, 0.25], [0, 0, 0.8], [0, 0], 0.2, 30, 0),
        ("Compact, offset", [0.30, 0.25], [0.15, 0, 0.8], [0, 0], 0.2, 30, 0),
        ("Compact, lower friction", [0.30, 0.25], [0.15, 0, 0.8], [0, 0], 0.1, 30, 0),
        ("Wide, offset", [0.45, 0.35], [0.15, 0, 0.8], [0, 0], 0.2, 30, 0),
        ("Wide, rear-weighted", [0.45, 0.35], [0.15, 0, 0.8], [-0.10, 0], 0.2, 30, 0),
        ("Wide, 10 N tool", [0.45, 0.35], [0.15, 0, 0.8], [0, 0], 0.2, 10, 0),
        *(
            (
                "Wide, CG and leveling allowance",
                [0.45, 0.35],
                [0.15, 0, 0.8],
                cg,
                0.2,
                30,
                25,
            )
            for cg in product((-0.05, 0.05), repeat=2)
        ),
    ]:
        row = dict(label=label, **study.assess(half, root, cg, mu, f, uneven))
        row["no_slip"]["witness_pad_reactions_n"] = verify_floor(row)
        rows.append(row)
    report = dict(
        samples=len(study.w), trace_sha256=digest(study.trace_path), cases=rows
    )
    (OUT / "floor-envelope.json").write_text(json.dumps(report, indent=2) + "\n")
    with (OUT / "support-comparison.csv").open("w") as fp:
        w = csv.writer(fp)
        w.writerow(
            [
                "installation",
                "half_x_m",
                "half_y_m",
                "arm_root_x_m",
                "arm_root_height_m",
                "bench_cg_x_m",
                "bench_cg_y_m",
                "friction",
                "external_load_n",
                "foot_error_n",
                "no_tip_kg",
                "all_four_loaded_kg",
                "no_slip_lower_kg",
                "no_slip_sufficient_kg",
            ]
        )
        for r in rows:
            w.writerow(
                [
                    r["label"],
                    *r["half_span_m"],
                    r["root_xyz_m"][0],
                    r["root_xyz_m"][2],
                    *r["bench_cg_xy_m"],
                    r["friction"],
                    r["tool_force_n"],
                    r["foot_error_n"],
                    r["no_tip"]["min_bench_kg"],
                    r["all_feet_loaded"]["min_bench_kg"],
                    r["no_slip_lower_kg"],
                    r["no_slip"]["min_bench_kg"],
                ]
            )
    wide = rows[3]
    feet = np.array(wide["feet_xy_m"])
    sign = np.sign(feet[:, 0] * feet[:, 1])
    sign *= sign[np.argmax(wide["per_foot_demand_n"])]
    scales = np.full(4, 60 * G / 4)
    weighing = {
        k: compare_weighing(wide, n, np.full(4, 1.0))
        for k, n in (("uniform", scales), ("diagonal", scales - 35 * sign))
    }
    assert (
        weighing["uniform"]["all_pads_have_reserve"]
        and not weighing["diagonal"]["all_pads_have_reserve"]
    )
    (OUT / "simulated-weighing.json").write_text(json.dumps(weighing, indent=2) + "\n")
    with (OUT / "weighing-template.csv").open("w") as fp:
        wr = csv.writer(fp)
        wr.writerow(["x_m", "y_m", "normal_n", "error_n"])
        for x, y in feet:
            wr.writerow([x, y, "", ""])
    fig = plt.figure(figsize=(11.7, 8.3))
    fig.text(
        0.06,
        0.93,
        "Floor support under arm motion and powered stops",
        fontsize=20,
        weight="bold",
        color="#183c48",
    )
    fig.text(
        0.06,
        0.87,
        f"{len(study.w):,} simulated states    /    Root height 0.80 m    /    Level bench with four contact pads",
        fontsize=11,
    )
    ax = fig.add_axes([0.26, 0.30, 0.66, 0.49])
    plotted = [*rows[:6], max(rows[6:], key=lambda r: r["no_slip"]["min_bench_kg"])]
    for off, key, label, color in [
        (-0.23, "no_tip", "Tipping edge", "#a7c8c5"),
        (0, "all_feet_loaded", "Four pads loaded", "#528f91"),
        (0.23, "no_slip", "Four pads with friction", "#234958"),
    ]:
        vals = [r[key]["min_bench_kg"] for r in plotted]
        y = np.arange(len(vals)) + off
        ax.barh(y, vals, height=0.22, label=label, color=color)
        if key == "no_slip":
            for i, v in enumerate(vals):
                ax.text(v + 1, y[i], f"{v:.1f}", va="center", fontsize=8)
    ax.set_yticks(range(len(plotted)), [r["label"] for r in plotted])
    ax.invert_yaxis()
    ax.set_xlabel("Required stationary bench mass (kg)")
    ax.set_xlim(0, max(r["no_slip"]["min_bench_kg"] for r in plotted) * 1.13)
    ax.legend(
        loc="lower center",
        bbox_to_anchor=(0.46, -0.27),
        ncol=3,
        frameon=False,
        fontsize=9,
    )
    fig.text(
        0.06,
        0.13,
        "Compact pad spacing is 600 × 500 mm. Wide spacing is 900 × 700 mm. Offset puts the root 150 mm toward +X.",
        size=10,
    )
    fig.text(
        0.06,
        0.075,
        "Requirements exclude the modeled arm, foot and plate. Measure frame mass, CG, pad loading and friction before installation.",
        size=10,
    )
    fig.savefig(OUT / "floor-review.pdf")
    plt.close(fig)
    print([(r["label"], round(r["no_slip"]["min_bench_kg"], 2)) for r in plotted])


if __name__ == "__main__":
    main()
