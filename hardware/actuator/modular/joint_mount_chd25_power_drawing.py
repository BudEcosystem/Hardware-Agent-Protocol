"""Issue the six-axis power harness fit sheet, clamp quantities and branch sensitivity."""

import csv
import json
from hashlib import sha256

from matplotlib import pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

from joint_mount_chd25_power_spans import DEST, OUT


def read(name):
    return json.loads((DEST / name).read_bytes())


def table(path, header, rows):
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def sheet(pdf, title, subtitle, headings, rows, foot):
    fig, ax = plt.subplots(figsize=(11.69, 8.27))
    fig.subplots_adjust(left=0.06, right=0.95, bottom=0.05, top=0.95)
    ax.axis("off")
    ax.text(
        0,
        0.98,
        title,
        fontsize=21,
        transform=ax.transAxes,
        va="top",
        weight="bold",
        color="#203845",
    )
    ax.text(
        0,
        0.885,
        subtitle,
        fontsize=11,
        transform=ax.transAxes,
        va="top",
        linespacing=1.5,
    )
    t = ax.table(
        cellText=rows,
        colLabels=headings,
        cellLoc="left",
        colLoc="left",
        bbox=(0, 0.31, 1, 0.49),
    )
    t.auto_set_font_size(False)
    t.set_fontsize(10)
    for (i, j), cell in t.get_celld().items():
        cell.set_linewidth(0.35)
        cell.set_edgecolor("#bdc8cc")
        cell.set_facecolor(
            "#dce9ea" if i == 0 else ("#f4f7f7" if i % 2 == 0 else "#ffffff")
        )
    ax.text(
        0, 0.26, foot, fontsize=10, transform=ax.transAxes, va="top", linespacing=1.65
    )
    pdf.savefig(fig)
    plt.close(fig)


def run():
    study = read("length-study.json")
    cad = read("seated-cad-check.json")
    wrist = read("wrist-reroute.json")["fit_study_candidate"]
    assert cad["clamps_clock_quarters"] == study["clocks_quarters"]
    assert (
        cad["step_sha256"]
        == sha256((DEST / "six-axis-power-dress-fit.step").read_bytes()).hexdigest()
    )
    rows = list(csv.DictReader((DEST / "span-schedule.csv").open()))
    for r in rows:
        name = f"P{r['branch']}-J{r['span']}-J{int(r['span']) + 1}"
        assert abs(cad["lengths_mm"][name][0] - float(r["free_length_mm"])) < 0.001
    clamps = []
    for j, clock in enumerate(study["clocks_quarters"], 1):
        for off in [0, 2] if j <= 2 else [0]:
            branches = range(max(3, j), 7) if off == 0 else range(j, 3)
            for b in branches:
                x = [-5, 5][b - 1] if off == 2 else [-15, -5, 5, 15][b - 3]
                clamps.append(
                    [
                        j,
                        "auxiliary" if off else "main",
                        90 * ((clock + off) % 4),
                        f"P{b}",
                        x,
                        f"terminate at J{j}" if j == b else f"continue toward J{j + 1}",
                    ]
                )
    table(
        DEST / "clamp-arrangement.csv",
        [
            "stator",
            "bank",
            "clock deg",
            "power branch",
            "local channel X mm",
            "routing",
        ],
        clamps,
    )
    assert len(clamps) == 21 and len({(r[0], r[1]) for r in clamps}) == 8
    base = OUT.parent / "chd-20/metrology/dc-bus/terminals/mechanics/post-clamp"
    hardware = list(csv.DictReader((base / "bom.csv").open()))
    table(
        DEST / "fit-study-bom.csv",
        ["item", "quantity", "unit", "fit-study specification"],
        [
            [
                r["Item"],
                8 * int(r["Per station"]),
                "each",
                r["Material / purchase"]
                + (
                    " • 25469 profile, free groove Ø5.20 mm"
                    if r["Item"] == "liner"
                    else ""
                ),
            ]
            for r in hardware
        ]
        + [
            [
                "HELU 25469",
                round(study["total_interclamp_mm"] / 1000, 3),
                "m",
                "Free spans in this rejected routing study. Additional cable is needed in grips, cabinet, and at drive terminations.",
            ]
        ],
    )
    cmass = (
        json.loads(
            (
                base
                / "cable-spans/root/cabinet/guided/roboflex-25469/clamp-properties.json"
            ).read_bytes()
        )["mass_kg"]
        * 8
    )
    power = []
    for branch in range(1, 7):
        free = (
            sum(float(r["free_length_mm"]) for r in rows if int(r["branch"]) == branch)
            / 1000
        )
        for c in (20, 70):
            # A two-conductor DC loop. Ignore contacts and unmodelled lengths.
            ohm = free * 2 * 0.0195 * (1 + 0.00393 * (c - 20))
            for amp in (5, 10, 15):
                power.append([branch, free, c, amp, ohm, amp * ohm, amp**2 * ohm])
    table(
        DEST / "branch-drop-screen.csv",
        [
            "branch",
            "free jacket m",
            "assumed conductor C",
            "hypothetical DC A",
            "loop ohm",
            "drop V",
            "copper loss W",
        ],
        power,
    )
    reports = [
        (n, read(path + "segment-review.json"))
        for n, path in [
            ("Shortest bend-feasible", "shortest/"),
            ("Reclocked", "clocked/"),
            ("Adjusted lengths", "adjusted/"),
            ("Revised J6 feed", ""),
        ]
    ]
    final = reports[-1][1]
    w = final["worst"]
    with PdfPages(DEST / "harness-review.pdf") as pdf:
        sheet(
            pdf,
            "Six-axis DC harness fit study",
            "CHD-25 microscope configuration   /   TA90-A   /   Workcell registration in mm\nDisposition: hold the harness for rerouting. Jacket interference remains during the microscope missions.",
            [
                "Fit study",
                "Overlapping stops",
                "Clear stops",
                "Undecided stops",
                "Overlapping pairs¹",
            ],
            [
                [
                    label,
                    r["poses_with_jacket_overlap"],
                    r["poses_proven_clear"],
                    r["poses"]
                    - r["poses_with_jacket_overlap"]
                    - r["poses_proven_clear"],
                    sum(x["proven_overlaps"] for x in r["observations"]),
                ]
                for label, r in reports
            ],
            f"¹ Total across 418 settled positions, 105 jacket pairs at each. Bounded curve-to-chord error is included in the comparison.\nThe revised J5–J6 feed uses {wrist['length_mm']} mm between grips with {wrist['exit_deg']}° circular exits. Its minimum jacket-to-fixture clearance\nis at least {wrist['fixture_lower_mm']:.1f} mm over the recorded stops, including all four arbor rotation envelopes.\nThe complete seated-focus STEP contains {cad['reopened_solids']} solids. Clamp clashes: {len(cad['clamp_interference'])}. Cable centerlines inside rigid solids: {len(cad['cable_center_inside_hardware'])} pairs.\nLimiting cable pair at {w['label']}: {' and '.join(w['pair'])}. See segment-review.json for its operation ID and clearance interval.",
        )
        bank_rows = []
        for j, clock in enumerate(study["clocks_quarters"], 1):
            items = [c for c in clamps if c[0] == j]
            bank_rows.append(
                [
                    f"J{j}",
                    f"{clock * 90}°",
                    f"{(clock + 2) % 4 * 90}°" if j <= 2 else "—",
                    ", ".join(c[3] for c in items if c[1] == "main"),
                    ", ".join(c[3] for c in items if c[1] == "auxiliary") or "—",
                ]
            )
        sheet(
            pdf,
            "Clamp and branch arrangement",
            "Eight copies of the same post clamp, indexed about local stator +Z. At 0°, the bridge spans the two +Y posts.\nChannel centers are at local X = −15, −5, +5 and +15 mm, Y = 64 mm. The metal faces are at Z = 57 and 75 mm.",
            [
                "Stator",
                "Main clock",
                "Auxiliary clock",
                "Main branch IDs",
                "Auxiliary IDs",
            ],
            bank_rows,
            f"Six protected feeds terminate at their respective stators. The J6 drive and its power connector are upstream of the J6 rotor.\nThe bare 5.5 mm jacket is a geometric candidate. Across 15 spans the free cable totals {study['total_interclamp_mm'] / 1000:.3f} m.\nModeled mass is {cmass:.3f} kg for the eight clamp assemblies and {study['total_interclamp_mm'] / 1000 * 0.048:.3f} kg for the free jackets.\nThe branch-drop CSV uses 19.5 mΩ/m per core at 20°C and a 0.00393/K temperature coefficient. DC loads are hypothetical.\nSelect conductor and protection against actual drive input current, bundled temperature, terminals and supplier limits.",
        )
        schedule = [
            [
                r["span"] + " → " + str(int(r["span"]) + 1),
                "P" + r["branch"],
                f"{float(r['free_length_mm']):.0f}",
                f"{float(r['exit_deg']):.0f}°",
                f"{float(r['minimum_middle_radius_mm']):.1f}",
            ]
            for r in rows
        ]
        sheet(
            pdf,
            "Moving span dimensions",
            "Candidate geometry for inspection   /   Dimensions in mm   /   Free length excludes both grips\nThe end bends have 48 mm centerline radius. The flexible-jacket centerline target is 44 mm.",
            [
                "Stator span",
                "Power branch",
                "Free length",
                "Exit angle",
                "Min. cubic radius",
            ],
            schedule,
            "The curvature screen covers each moving joint from −65° to +65° in 0.5° increments and the recorded stops.\nTwo circular ends and a cubic center represent an imposed shape. The physical harness needs guides and strain relief to hold its path.\nOpen the STEP or Blender scene at the first seated focus pose. Cable colors distinguish the power branches in Blender.\nThe next mechanical iteration must separate the proximal loops throughout travel, then include the cabinet tails and CAN trunk.\nMeasure motion, elastic reactions, voltage drop, heat and cable life on the assembled hardware.",
        )

        microscope = read("microscope-refusal/review.json")
        park = read("park-interference.json")
        trials = [
            ("Geometry only", read("hms-terse-retry.json")),
            ("Cause and recovery", read("hms-harness-trial.json")),
        ]
        results = []
        for description, trial in trials:
            assert (
                trial["schedule_sha256"]
                == sha256((DEST / "span-schedule.csv").read_bytes()).hexdigest()
            )
            assert (
                trial["observations"][0]["value"] == trial["observations"][-1]["value"]
            )
            assert trial["operation"]["operationId"] == trial["idempotent_replay_id"]
            assert trial["installed_assembly"] != trial["bare_assembly"]
            assert trial["stale_configuration_error"]["bhmsCode"] == "OUT_OF_RANGE"
            assert not any(
                op["error"]["mayHaveActed"]
                for op in [trial["operation"], *trial["fresh_retries"]]
            )
            results.append(
                [
                    description,
                    trial["agent_action"],
                    len(trial["fresh_retries"]),
                    trial["final_agent_action"],
                    trial["operation"]["effect"],
                ]
            )
        sheet(
            pdf,
            "First transfer with the harness fitted",
            "Real local Qwen3-4B-Instruct   /   Official MCP client   /   HMS arm endpoint   /   Simulated load and motor encoders",
            [
                "Device diagnostic",
                "First decision",
                "Fresh retries",
                "Final decision",
                "Motion effect",
            ],
            results,
            f"At park, native CAD places a ball of radius {park['common_ball_radius_mm']:.2f} mm inside two power jackets. "
            f"The overlap occupies at least {park['swept_jacket_intersection_lower_mm3']:.1f} mm³.\n"
            "HMS rejected the bare-arm configuration ID. With the fitted ID, the simulated drive detected interference before motion.\n"
            "A repeat of the same operation key returned its existing receipt. Each fresh retry shown above acquired its own operation.\n"
            "The diagnostic comparison exposed the model to free-text errors. The four-control mission received the full failed operation.\n"
            f"The full microscope client held after one transfer attempt. Independent replay verified {microscope['pngs_verified']} fresh camera frames and {microscope['native_witnesses_verified']} shaft-reader records.\n"
            f"The agent's final verdict was {microscope['agent']}. The earlier successful microscope runs used the arm without the moving DC harness.",
        )
    (DEST / "reproduction.txt").write_text("""CHD-25 bench harness study
Run the checkout scripts from hardware/actuator/modular. Use the microscope acceptance environment for numerical and HMS runs, CadQuery/OpenCascade for STEP, and Blender 4.5 for the render. Scripts import the existing arm, cable and generic HMS modules from the checkout.

1. Generate the shortest baseline with joint_mount_chd25_power_spans.py --shortest. Replay its schedule with the motion script's folder option, then run the review script on that same folder.
2. Run joint_mount_chd25_power_spans.py, joint_mount_chd25_power_motion.py, and joint_mount_chd25_power_review.py for the reclocked layout.
3. Run joint_mount_chd25_power_adjust.py and joint_mount_chd25_power_review.py. Run joint_mount_chd25_power_cad.py with CadQuery for the adjusted reference fit.
4. In CadQuery run joint_mount_chd25_power_wrist.py --extract. In the simulation environment run the same script without --extract. Read both the chosen-fit candidate and the design acceptance verdict in wrist-reroute.json.
5. Replay joint_mount_chd25_power_motion.py and joint_mount_chd25_power_review.py, then run joint_mount_chd25_power_cad.py and repeat with --park-witness in CadQuery.
6. Run joint_mount_chd25_power_trial.py --terse and then joint_mount_chd25_power_trial.py with the local model service. Run joint_mount_chd25_four_knob_trial.py --power-dress --field original --out <fresh folder> and replay the result with joint_mount_chd25_four_knob_review.py. Use joint_mount_chd25_power_drawing.py for the PDF, clamp BOM and resistance calculations.
7. Run joint_mount_chd25_power_render.py <temporary mesh file.npz> in CadQuery. In Blender use --background --python joint_mount_chd25_power_render.py -- --render <temporary mesh file.npz>.

The clearance bounds cover the recorded settled poses. Interpolation between operations, cable weight and stiffness, connector tails, CAN trunk and physical pullout, temperature and life testing remain open. Use fixture-bounds.json for the 52 stationary shapes including conservative full-rotation bounds for the four arbors.
""")


if __name__ == "__main__":
    run()
