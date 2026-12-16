"""Publish fitted CHD-25 assembly views, a dimensioned section and measured design limits."""

import json
import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from joint_mount_chd25_layout import OUT
from joint_mount_chd_sheet import page, note, section


def read(name):
    return json.loads((OUT / name).read_bytes())


def prints():
    info = {}
    typ = np.dtype([("normal", "<f4", 3), ("v", "<f4", (3, 3)), ("attr", "<u2")])
    for k in ("stator-carrier", "rotor-adapter"):
        with (OUT / (k + "-fit.stl")).open("rb") as f:
            f.seek(80)
            n = int.from_bytes(f.read(4), "little")
            soup = np.fromfile(f, dtype=typ)["v"].astype(float)
        vs, idx = np.unique(soup.reshape(-1, 3), axis=0, return_inverse=True)
        faces = idx.reshape(-1, 3)
        edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
        _, counts = np.unique(np.sort(edges, axis=1), return_counts=True, axis=0)
        assert len(faces) == n and np.all(counts == 2)
        vol = (
            np.einsum("ij,ij->i", soup[:, 0], np.cross(soup[:, 1], soup[:, 2])).sum()
            / 6
        )
        cad = read(k + "-fea.json")["results"][-1]["cad_volume_mm3"]
        assert 0.995 < vol / cad < 1.005 and abs(vs[:, 2].min()) < 1e-5
        info[k] = dict(
            triangles=n,
            volume_mm3=vol,
            cad_mm3=cad,
            dimensions_mm=np.ptp(vs, axis=0).tolist(),
            closed=True,
        )
    (OUT / "print-readback.json").write_text(json.dumps(info, indent=2) + "\n")


def pictures(fig, names):
    for i, (name, title) in enumerate(names):
        ax = fig.add_axes([0.055 + i * 0.485, 0.31, 0.43, 0.52])
        ax.imshow(plt.imread(OUT / name))
        ax.axis("off")
        ax.set_title(title, size=12)


def run():
    prints()
    load = read("loads.json")
    slow = read("loads-150.json")
    clocks = read("clock-study.json")
    prec = read("precision.json")["results"]
    with PdfPages(OUT / "design-review.pdf") as pdf:
        fig = page(
            "Six-axis arm with the fitted CHD-25-100",
            "Six identical 48 V rotary modules and five indexed elbows. The payload is 0.25 kg at a 70 mm offset in the dynamics model.",
        )
        pictures(
            fig,
            [
                ("chd25-arm.png", "Original clocks, assembled"),
                ("chd25-exploded.png", "Ten inter-module seams"),
            ],
        )
        note(
            fig,
            0.067,
            0.24,
            "Physical build",
            "288 structural pieces in 294 CAD solids. Each drive is represented\nby separate housing and rotor envelopes. The faces are 160 mm apart.",
        )
        note(
            fig,
            0.53,
            0.24,
            "Scope of the drawing",
            f"Estimated configured mass {load['mass_kg']:.2f} kg, including the payload\nand installation allowances. Supplier connector and brake data remain open.",
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = page(
            "Adapter seats, bolt circles and service clearances",
            "Diagonal axial section through the posts. Dimensions in millimetres. Nominal thread gauges and register clearances require supplier tolerances.",
        )
        ax = fig.add_axes([0.07, 0.13, 0.46, 0.67])
        section(ax, OUT / "arm-mesh.npz")
        note(
            fig,
            0.56,
            0.77,
            "Stator carrier  /  blue",
            "Seat at Z132. Housing register Ø90.10 × 1.5.\n8 × Ø3.40 on Ø77. Eight M3 × 12 screws at Z139.\n5 mm nominal engagement and 1 mm blind-depth reserve.",
        )
        note(
            fig,
            0.56,
            0.57,
            "Rotor adapter  /  gold",
            "Seat at Z137. Register Ø46.08 × 1.1.\n8 × Ø4.50 on Ø35. Counterbores Ø7.60 to Z150.5.\nM4 × 20 screws engage 6.5 mm, with 1.5 mm reserve.",
        )
        note(
            fig,
            0.56,
            0.37,
            "Assembly order",
            "Use the four original posts. Fit the carrier and stator screws\nbefore the hub. Verified axial driver paths clear nearby solids\nby 3.01 mm at the stator and 2.00 mm at the rotor.",
        )
        note(
            fig,
            0.56,
            0.175,
            "Cable passage",
            "Ø12 motor bore with a Ø7.5 bare jacket leaves 2.25 mm\nradial clearance. Check the plug and flex loop on the unit.",
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = page(
            "Holding torque and powered braking",
            "Gravity and a 10 N force in any direction at the tool. Traces use 15°/s simultaneous initial speed, assumed 0.20 kg·m² reflected inertia per joint.",
        )
        ax = fig.add_axes([0.10, 0.33, 0.5, 0.45])
        for r, label in ((load, "180°/s²"), (slow, "150°/s²")):
            row = r["achieved_on_sample"]["any_powered_stop"]
            tr = row["stop_trace"]
            ax.plot(
                [x["t"] * 1000 for x in tr],
                [abs(x["shaft_nm"][row["joint"] - 1]) for x in tr],
                label=label,
                lw=2,
            )
        ax.axhline(126, ls="--", color="black", lw=1, label="Catalog rated")
        ax.set(
            xlabel="Time after braking starts (ms)",
            ylabel="Limiting shaft torque (N·m)",
        )
        ax.legend()
        note(
            fig,
            0.65,
            0.73,
            "Gravity plus tool load",
            "79.53 N·m upright and 97.47 N·m at worst.\nEvery fixed mounting direction needs over 63 N·m\nsomewhere in the sampled range.",
        )
        note(
            fig,
            0.65,
            0.51,
            "Peak versus continuous duty",
            "The 180°/s² trace reaches 126.14 N·m.\nThe manufacturer lists 184 N·m peak. Permitted\npulse duration, repetition and brake energy are open.",
        )
        note(
            fig,
            0.07,
            0.22,
            "Slower stop",
            "150°/s² extends ideal travel from 0.625° to 0.750° at 15°/s. The sampled upper torque bound falls to 121.88 N·m.\nIf reflected inertia is 2.0 kg·m², that bound rises to 126.59 N·m. These are commanded powered stops without delay.",
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = page(
            "Where loaded positioning error comes from",
            "Free tool movement with a rigid base. Finite elements use nominal 6061-T6, clamped contact lands and the fitted STEP geometry.",
        )
        x = np.arange(3)
        vals = [
            prec[k]["mm"]
            for k in ("machined_bodies_only", "bodies_and_bearings", "assembled")
        ]
        ax = fig.add_axes([0.09, 0.35, 0.47, 0.39])
        ax.bar(x, vals, color=["#377784", "#9a793f", "#b46943"])
        ax.set_xticks(x, ["Machined bodies", "+ Bearings", "+ Drive"])
        ax.set_ylabel("Peak free-tip deflection at 10 N (mm)")
        for i, v in enumerate(vals):
            ax.text(i, v + 0.022, f"{v:.3f}", ha="center")
        ax.set_ylim(0, max(vals) * 1.2)
        note(
            fig,
            0.61,
            0.72,
            "Tip precision",
            "Encoder quantization alone reached 0.091 mm\nfor adverse half-count errors across the six axes.\nActual accuracy needs loaded external metrology.",
        )
        note(
            fig,
            0.61,
            0.53,
            "Assumptions",
            "Gear stiffness 13,000 N·m/rad. Bearing tilt\nstiffness 125,000 N·m/rad. Combined contact\nloads and bearing stiffness need supplier data.",
        )
        note(
            fig,
            0.07,
            0.24,
            "Clamp loads",
            "At 126 N·m and friction 0.15, uniform seat pressure requires 6.19 kN retained preload per M4 rotor screw and 2.63 kN per M3 stator screw.\nThese are calculated demands. Obtain allowable preload and thread strength, then verify retention and slip under combined load.",
        )
        pdf.savefig(fig)
        plt.close(fig)
        fig = page(
            "Rearranging the same six drives",
            "Three internal elbows were rotated by indexed quarter-turns. The selected clocks are 180°, 180° and 90°. The two end clocks stayed fixed.",
        )
        pictures(
            fig,
            [
                ("reclocked/chd25-reclocked.png", "Selected arrangement"),
                ("reclocked/chd25-reclocked-exploded.png", "Exploded assembly"),
            ],
        )
        v = clocks["validation"]
        b = v["baseline"]
        s = v["selected"]
        note(
            fig,
            0.07,
            0.24,
            "Independent 1,024-pose comparison",
            f"Shaft reserve, geometry and full motion rank passed in {b['usable']} original\nand {s['usable']} reclocked poses. Largest admitted horizontal reach increased\nfrom {b['reach_mm']:.0f} to {s['reach_mm']:.0f} mm in this comparison.",
        )
        note(
            fig,
            0.55,
            0.24,
            "Provisional bearing envelope",
            f"Including the 100 N·m / 1,000 N fixture screen leaves {b['within_bearing_and_usable']} original\nand {s['within_bearing_and_usable']} reclocked poses. Individual trajectories must also pass\nclearance, holding, drive, settling and bearing checks along the path.",
        )
        pdf.savefig(fig)
        plt.close(fig)
        audit = read("route-audit.json")
        v = clocks["combined_selection"]
        fig = page(
            "Which arrangement to take to the bench",
            "The same three primitives can provide different workspaces. Shaft torque, bearing moment and complete travel all affect the choice.",
        )
        ax = fig.add_axes([0.16, 0.39, 0.39, 0.37])
        ax.barh(
            ["Original clocks", "Long-reach clocks"],
            [
                v["reference"]["within_bearing_and_usable"],
                v["shaft_selection"]["within_bearing_and_usable"],
            ],
            color=["#377784", "#a97445"],
        )
        ax.set_xlim(0, 1024)
        ax.set_xlabel(
            "Poses passing geometry, rank, shaft and provisional bearing checks"
        )
        for i, r in enumerate((v["reference"], v["shaft_selection"])):
            n = r["within_bearing_and_usable"]
            ax.text(n + 8, i, str(n), va="center")
        note(
            fig,
            0.61,
            0.76,
            "Updated choice",
            "Under the provisional 100 N·m bearing limit, the\noriginal interior clocks (180°, 0°, 180°) ranked first\namong the 64 development arrangements.",
        )
        note(
            fig,
            0.61,
            0.55,
            "Independent comparison",
            "The chart shows a further 1,024 interior poses,\nseed 17047. The manufacturer has yet to supply\nthe combined-load bearing envelope.",
        )
        note(
            fig,
            0.07,
            0.27,
            "Real-model route on the long-reach arm",
            f"After a rejected move, {audit['model']} selected a checked route to {audit['horizontal_reach_mm']:.2f} mm horizontal reach. HMS completed it under 10 N lateral load.\nIndependent replay found {audit['max_drive_nm']:.2f} N·m peak drive torque and {audit['max_bearing_tilt_bound_nm']:.2f} N·m peak bearing-moment bound. The original unsynchronized approach had failed to settle.",
        )
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    run()
