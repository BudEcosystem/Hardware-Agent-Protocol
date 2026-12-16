"""Write the revised harness arrangement, bend layout and verification drawing."""

from hashlib import sha256
from pathlib import Path
import json
import numpy as np
from matplotlib import pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from joint_mount_chd25_fillet_fit import OUT, R
from joint_mount_chd25_fillet_route import full_curve
from joint_mount_chd25_power_drawing import sheet, table


def read(name):
    return json.loads((OUT / name).read_bytes())


def run():
    file = OUT / "installed-selection.json"
    digest = sha256(file.read_bytes()).hexdigest()
    rows = read(file.name)["rows"]
    stats = read("installed-selection-replay.json")
    fit = read("installed-selection-cad.json")
    grav = read("routed-gravity.json")
    self_check = read("self-clearance.json")
    for d in (stats, fit, grav, self_check):
        assert d["selection_sha256"] == digest
    assert (
        fit["step_sha256"]
        == sha256((OUT / "installed-selection-fit.step").read_bytes()).hexdigest()
    )
    clocks = [rows[0][2], *[next(c[3] for c in rows if c[0] == i) for i in range(1, 6)]]
    lengths = {b: 0 for b in range(1, 7)}
    schedule = []
    coordinates = []
    for i, b, ca, cb, *spec in rows:
        total = spec[0] + np.pi * R
        lengths[b] += total / 1000
        schedule.append([i, i + 1, f"P{b}", ca * 90, cb * 90, round(total, 4), *spec])
        # Three actual points define each major arc and its spatial plane. The
        # circle signs are determined by following the jacket from J_i to J_i+1.
        pts, _, _ = full_curve(i, b, (ca, cb), np.array([0.0]), spec, 2)
        parts = []
        for j in range(9):
            a, m, z = pts[0, 2 * j : 2 * j + 3]
            center = normal = None
            if j % 2 == 0:
                u, v = m - a, z - a
                normal = np.cross(u, v)
                normal /= np.linalg.norm(normal)
                center = a + np.linalg.solve(
                    np.stack([2 * u, 2 * v, normal]), [u @ u, v @ v, 0]
                )
                angle = 2 * np.arcsin(np.clip(np.linalg.norm(z - a) / (2 * R), 0, 1))
                np.testing.assert_allclose(
                    np.linalg.norm(np.stack([a, m, z]) - center, axis=1), R, atol=1e-6
                )
                piece = R * angle
            else:
                angle = 0
                piece = np.linalg.norm(z - a)

            def vec(x):
                return [""] * 3 if x is None else [round(float(k), 6) for k in x]

            coordinates.append(
                [
                    i,
                    b,
                    j + 1,
                    "arc" if center is not None else "line",
                    round(piece, 6),
                    round(np.degrees(angle), 6),
                    *vec(a),
                    *vec(m),
                    *vec(z),
                    *vec(center),
                    *vec(normal),
                ]
            )
            parts.append(piece)
        assert abs(sum(parts) - total) < 0.001, (i, b, parts)
    table(
        OUT / "span-arrangement.csv",
        [
            "from stator",
            "to stator",
            "branch",
            "from bank clock deg",
            "to bank clock deg",
            "full free length mm",
            "middle path mm",
            "middle radial yaw deg",
            "source corner reach mm",
            "target corner reach mm",
            "middle Z shift mm",
        ],
        schedule,
    )
    table(
        OUT / "park-bend-coordinates.csv",
        [
            "source stator",
            "branch number",
            "element",
            "type",
            "element length mm",
            "sweep deg",
            *[
                f"{what} {k}"
                for what in (
                    "start mm",
                    "halfway mm",
                    "end mm",
                    "arc center mm",
                    "unit normal",
                )
                for k in "XYZ"
            ],
        ],
        coordinates,
    )
    clamps = []
    for axis, clock in enumerate(clocks, 1):
        for b in range(axis, 7):
            offset = 2 if b < 3 else 0
            x = [-5, 5][b - 1] if b < 3 else [-15, -5, 5, 15][b - 3]
            clamps.append(
                [
                    axis,
                    "opposed" if offset else "main",
                    90 * ((clock + offset) % 4),
                    f"P{b}",
                    x,
                    "terminate" if b == axis else "through",
                ]
            )
    table(
        OUT / "bank-arrangement.csv",
        ["stator", "bank", "clock deg", "branch", "channel X mm", "destination"],
        clamps,
    )
    drop = []
    for b, free_m in lengths.items():
        for t in (20, 70):
            ohm = 2 * free_m * 0.0195 * (1 + 0.00393 * (t - 20))
            for amps in (5, 10, 15):
                drop.append([b, free_m, t, amps, ohm, amps * ohm, amps**2 * ohm])
    table(
        OUT / "free-branch-drop.csv",
        [
            "DC branch",
            "free jacket m",
            "copper C",
            "assumed DC A",
            "loop ohm",
            "drop V",
            "loss W",
        ],
        drop,
    )
    allchecks = stats["checks"]["all_samples"]
    verified = read("installed-mission/review.json")
    assert verified["system"] == "verified" and verified["independent_pass"]
    c = allchecks["worst_pair"]["jacket_lower_mm"]
    with PdfPages(OUT / "routed-harness-review.pdf") as pdf:
        fig = plt.figure(figsize=(11.69, 8.27))
        fig.text(
            0.06,
            0.92,
            "Six-axis arm with the moving DC harness",
            fontsize=22,
            weight="bold",
            color="#203845",
        )
        fig.text(
            0.06,
            0.865,
            "NA-CHD-25-100  /  Seated on the focus control  /  481 modeled solids",
            fontsize=12,
        )
        ax = fig.add_axes([0.045, 0.06, 0.65, 0.77])
        ax.imshow(plt.imread(OUT / "installed-selection-fit.png"))
        ax.axis("off")
        fig.text(0.72, 0.73, "Fitted hardware", fontsize=14, weight="bold")
        fig.text(
            0.72,
            0.68,
            "6 protected DC feeds\n8 clamp banks¹\n15 moving cable spans\n48 mm nominal bend radius",
            fontsize=11,
            va="top",
            linespacing=1.7,
        )
        fig.text(0.72, 0.44, "Qualification", fontsize=14, weight="bold")
        fig.text(
            0.72,
            0.39,
            "Recorded and interpolated poses\nclear the modeled route screen.\nActual jacket shape, fatigue,\nretention, thermal loading and\ninstalled CAN remain open.",
            fontsize=10,
            va="top",
            linespacing=1.6,
        )
        fig.text(
            0.06,
            0.035,
            "¹ Each bank includes a bridge, jacket cap, split inserts, two post clamps and fasteners. Dimensions in mm.",
            fontsize=9,
        )
        pdf.savefig(fig)
        plt.close(fig)
        sheet(
            pdf,
            "Span schedule and clocking",
            "End ports follow their local stators. Each 90° end arc and the three internal fillets have a 48 mm centerline radius.",
            ["From → to", "Branch", "Main clock, start/end", "Free length (mm)"],
            [
                [f"J{r[0]} → J{r[1]}", r[2], f"{r[3]}° / {r[4]}°", f"{r[5]:.2f}"]
                for r in schedule
            ],
            f"Total free cable is {sum(lengths.values()):.3f} m. Grip allowances, cabinet tails and drive connector tails require separate measurements.\nBanks on J1 and J2 have opposed grips for P1 and P2. Use bank-arrangement.csv for each channel.\nPark-bend-coordinates.csv locates every line and arc in the upstream joint input frame. All joint angles are zero at park.\nThe bench former has a 45.25 mm contact radius for the 5.5 mm jacket. Measure the printed contour and the actual jacket diameter.\nLay the jacket along the contour without stretching it. Guide placement and cable motion still need a physical bench trial.",
        )
        metrics = [
            ["Cable–cable separation", f"{c:.3f} mm", "Lower bound at sampled poses"],
            [
                "Fixture / shaft envelopes",
                f"{allchecks['minimum_fixture_lower_mm']:.3f} mm",
                "52 shapes; full arbor rotation",
            ],
            [
                "Joint / clamp envelopes",
                f"{allchecks['minimum_body_envelope_lower_mm']:.3f} mm",
                "Motor, flange, post and clamp bounds",
            ],
            [
                "Park, full CAD",
                f"{fit['park']['minimum_cable_gap_mm']:.3f} mm",
                "Exact centerline gap less jacket OD",
            ],
            [
                "Seated focus, full CAD",
                f"{fit['focus']['minimum_cable_gap_mm']:.3f} mm",
                "370 workcell solids and 96 clamp parts",
            ],
            [
                "Self-clearance",
                f"{self_check['minimum_mm']:.2f} mm",
                "Nonlocal portions; bound capped at 8 mm",
            ],
        ]
        sheet(
            pdf,
            "Clearance through the microscope motions",
            f"{allchecks['count']:,} sampled poses over five missions, including 418 stops. Largest interpolation interval is one degree on any axis.",
            ["Check", "Clearance", "Scope"],
            metrics,
            f"Near the tightest pair, equal jacket offsets toward one another would use the modeled margin at {c / 2:.3f} mm per centerline.\nThe jacket OD, mounting errors, elastic sag and motion between samples require a tolerance study. Cable shapes are imposed.\nNative CAD checks the complete arm, including the intended clamp exits.\nThe distal-only variant passed the cable-pair replay but encountered the J1 clamp. Its live job held on alignment.\nThe fitted revision changes the proximal routing and retains the revised wrist loop.",
        )
        metrics = [
            ["Free jackets", f"{grav['cable_mass_kg']:.3f} kg", "48 g/m"],
            [
                "Eight clamps",
                f"{grav['clamp_mass_kg']:.3f} kg",
                "CAD material and modeled fasteners",
            ],
            [
                "Added vertical reaction",
                f"{grav['added_vertical_base_force_n']:.2f} N",
                "Eight clamps and 15 free spans",
            ],
            [
                "Added base overturning",
                f"{grav['added_base_overturning_moment_max_nm']:.2f} N·m",
                "Peak over recorded stops",
            ],
            [
                "Peak static joint demand",
                f"{grav['maximum_total_nm']:.2f} N·m",
                "10 N tool force in any direction",
            ],
            [
                "Live four-control job",
                f"{verified['leased_moves']} arm moves",
                f"{verified['png_count']} camera frames, {verified['native_witness_count']} reader records",
            ],
        ]
        sheet(
            pdf,
            "Gravity loading and live microscope verification",
            "The sampled gravity calculation includes the mass and moving center of each free cable section.",
            ["Quantity", "Result", "Evidence"],
            metrics,
            "Gravity demand is computed from the change in gravitational potential as each joint rotates. Values exclude cable stiffness and hysteresis.\nSupply selection needs actual DC draw, simultaneous demand and regeneration. The voltage-drop table only covers the free spans.\nThe real local model operated the simulated camera, focus, stage X/Y and illumination through the generic HMS endpoints.\nThe twin withheld trajectories that failed its cable screen. The native reader and decoded images independently verify dial and optical response.\nPhysical guidance, repeatability, stop behavior and power-off gravity retention remain open.",
        )
        if (OUT / "installed-selection-critical-cad.json").exists():
            critical = read("installed-selection-critical-cad.json")
            critical_rows = [
                [
                    label,
                    f"{v['minimum_cable_gap_mm']:.3f}",
                    str(len(v["clamp_interference"])),
                    str(len(v["cable_to_hardware_penetrations"])),
                ]
                for label, v in critical.items()
                if isinstance(v, dict)
            ]
            sheet(
                pdf,
                "Native CAD at the limiting arm poses",
                "The cable solids and the complete arm are transformed to each replay witness. Each cable is swept again at that pose.",
                [
                    "Witness from replay",
                    "Cable–cable gap mm",
                    "Clamp interference",
                    "Jacket / hardware hits",
                ],
                critical_rows,
                "The fixture STEP uses the indexed focus geometry. The replay independently encloses the full rotation of each arbor.\nThe critical CAD report records joint angles, reconstructed lengths, near-hardware distances and any intersecting pairs.\nA complete CAD distance check at these poses complements the simpler joint envelopes used throughout the motion replay.",
            )
        campaign = read("five-mission-review.json")
        assert campaign["selection_sha256"] == digest
        titles = {
            "installed-mission": "Original field",
            "installed-dim": "Dim field",
            "installed-reverse": "Reversed focus",
            "installed-jam": "Jammed Y stage",
            "installed-disconnected": "Disconnected focus",
        }
        cases = [
            [titles[name], v["system"], v["moves"], v["frames"], v["readers"]]
            for name, v in campaign["cases"].items()
        ]
        sheet(
            pdf,
            "Five live-model microscope jobs",
            "Local Qwen3-4B-Instruct through MCP and HMS. All five runs use the same fitted six-axis configuration.",
            [
                "Condition",
                "Job result",
                "Leased moves",
                "Verified images",
                "Reader records",
            ],
            cases,
            f"The three healthy cases used image and dial measurements to confirm illumination, horizontal and vertical stage position, and focus.\nThe jam and disconnected-focus cases held after the downstream response failed its check.\nThe five runs produced {campaign['total_frames']} PNGs. Independent replay reopened the images and checked the measured bead against the reference volume.\nA finer cable replay examined {campaign['distinct_attained_poses']:,} distinct measured joint configurations. The camera and shaft hardware were simulated.",
        )
    (OUT / "READ-FIRST.txt").write_bytes(
        Path(__file__).with_name("chd25-rounded-handoff.txt").read_bytes()
    )
    print(len(coordinates), "geometric elements,", len(schedule), "span layouts")


if __name__ == "__main__":
    run()
