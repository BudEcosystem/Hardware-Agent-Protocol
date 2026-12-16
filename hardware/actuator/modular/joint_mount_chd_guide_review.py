"""Build the engineering review and check links between the bench fit, twin and live episodes."""

import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle
import numpy as np

from joint_mount_chd_layout import digest
from joint_mount_chd_guide_tensor import matrix

D = (
    Path(__file__).resolve().parent
    / "generated/post-mount/chd-20/bearing-loads/guide-calibration"
)
LIVE = D.parents[1] / "simulation/13000/bearing-gravity"
GREEN = "#167267"
BLUE = "#245779"
ORANGE = "#ac5525"


def read(p):
    return json.loads(p.read_text())


def verify():
    fits = read(D / "synthetic-fits.json")
    blind = read(D / "blind-results.json")
    cases = read(D / "insertion-results.json")
    clock = read(D / "orientation-sweep.json")
    stress = read(D / "orientation-validation.json")
    assert (
        cases["fit_sha256"] == clock["fits_sha256"] == digest(D / "synthetic-fits.json")
    )
    assert stress["selection_sha256"] == digest(D / "orientation-sweep.json")
    assert len(clock["samples"]) == 72 and len(stress["samples"]) == 156
    assert all(r.get("max_residual_n",1) < 2e-7 for r in clock["samples"])
    assert all(len(c["checks"]) == 16 for c in blind.values())
    assert all(
        r["radial_and_tilt_pass"] and r["peak_guide_radial_n"] <= 20
        for r in stress["samples"]
    )
    assert len(cases["cases"]) == 4
    for name, rows in cases["cases"].items():
        assert blind[name]["nominal_matches_all"] and len(rows) == 55
        for r in rows:
            assert r["capture_pass"] and r["radial_and_tilt_pass"] == (
                name != "soft_vertical" or r["station"] != "focus"
            )
    assert not any(r["matched"] for r in blind["skew_fault"]["checks"])
    best = clock["best_sampled_rotation_deg"]
    chosen = next(r for r in clock["samples"] if r["rotation_deg"] == best)
    reports = {}
    ids = []
    hashes = {}
    for case in ("soft_tangent", "soft_vertical", f"clock{best}"):
        folder = LIVE / f"paired-tensor-{case}"
        a = read(folder / "bearing-audit.json")
        for name, h in a["source_sha256"].items():
            assert h == digest(folder / name)
        m = read(folder / "mechanics.json")
        terms = (
            chosen["compliance_yz_mm_n"]
            if case.startswith("clock")
            else fits[case]["fits"]["1"]["nominal_yz_mm_n"]
        )
        assert (
            a["focus_guide_compliance_yz_mm_n"]
            == terms
            == m["focus_guide_compliance_yz_mm_n"]
        )
        assert a["inspection_passed"] == (case != "soft_vertical")
        f = [r for r in m["contacts"] if r["station"] == "focus"]
        assert f and all(r["equilibrium_residual_n"] <= 2e-7 for r in f)
        assert all(r["peak_radial_n"] <= 20 for r in f)
        if not a["inspection_passed"]:
            assert "exceeds fixture tolerance" in a["observed_refusal"]["reason"]
            assert a["observed_refusal"]["effect"] == "none"
        ids.extend(t["result_id"] for t in read(folder / "result.json")["trace"])
        hashes[case] = digest(folder / "bearing-audit.json")
        reports[case] = a
    assert len(set(ids)) == len(ids)
    gauge = read(D / "mandrel-readback.json")
    assert (
        gauge["gauge_assembly_solids"]
        == read(D / "blender-readback.json")["meshes"]
        == 18
    )
    with (D / "mandrel-loads.csv").open() as file:
        for row in csv.DictReader(file):
            net, near, far, moment = map(float, row.values())
            assert abs(net - near - far) < 1e-12 and abs(moment) < 1e-12
    summary = dict(
        held_out_vectors=64,
        corrupted_vectors_refused=16,
        insertion_checks=sum(map(len, cases["cases"].values())),
        orientation_checks=len(clock["samples"]),
        chosen_orientation_perturbation_checks=len(stress["samples"]),
        model_calls=len(ids),
        live_frames=sum(r["frames"] for r in reports.values()),
        live_sha256=hashes,
        source_sha256={
            n: digest(D / n)
            for n in (
                "blind-results.json",
                "synthetic-fits.json",
                "insertion-results.json",
                "orientation-sweep.json",
                "orientation-validation.json",
                "gauge-station.step",
                "gauge-station.blend",
            )
        },
        measured_hardware=False,
    )
    (D / "campaign.json").write_text(json.dumps(summary, indent=2) + "\n")
    return fits, clock, stress, reports


def figure(title, sub):
    fig = plt.figure(figsize=(11.7, 8.3))
    fig.text(0.06, 0.945, title, fontsize=20, weight="bold", color="#17323d")
    fig.text(0.06, 0.900, sub, fontsize=11, color="#36515a")
    return fig


def draw():
    fits, clock, stress, reports = verify()
    best = clock["best_sampled_rotation_deg"]
    with PdfPages(D / "guide-calibration.pdf") as pdf:
        fig = figure(
            "Apply the guide test load at the journal land",
            "Removable gauge and two opposed loads  •  dimensions in mm  •  proposed physical fixture",
        )
        ax = fig.add_axes([0.04, 0.32, 0.57, 0.54])
        ax.imshow(plt.imread(D / "gauge-station.png"))
        ax.axis("off")
        fig.text(0.63, 0.78, "Machined journal and load pins", size=13, weight="bold")
        fig.text(
            0.63,
            0.54,
            "Ø11.998 nominal working journal\nØ20 body with two Ø3.03 cross bores\nØ3 × 32 ground load pins\n1.50 axial clearance to arbor\n0.041 centered radial gap in the CAD\nTwo optical sections at X −31.5 and −20.5",
            size=11,
            linespacing=1.6,
        )
        fig.text(
            0.63,
            0.39,
            "Position the nose at X −19.50.\nBalance gravity force and moment.\nCalibrate both force lines on a rigid master.",
            size=11,
            linespacing=1.5,
        )
        ax = fig.add_axes([0.07, 0.10, 0.85, 0.21])
        ax.set(xlim=(-85, -13), ylim=(-1.25, 1.4))
        ax.add_patch(Rectangle((-82, -0.09), 47, 0.18, color="#6b8b93"))
        ax.add_patch(Rectangle((-35, -0.05), 15.5, 0.10, color="#6b8b93"))
        ax.add_patch(Rectangle((-25, -0.22), 3.5, 0.44, fill=False, lw=2, color=BLUE))
        for x, sgn, label in [
            (-72, -1, "Rear −12.5 N"),
            (-42, 1, "Front +32.5 N"),
            (-23.25, 1, "Net +20 N"),
        ]:
            ax.annotate(
                "",
                xy=(x, sgn * 0.8),
                xytext=(x, 0),
                arrowprops=dict(
                    arrowstyle="-|>", lw=2, color=GREEN if x == -23.25 else ORANGE
                ),
            )
            ax.text(x, sgn * 1.03, label, ha="center", fontsize=10)
        ax.set_xlabel("Axial position relative to the post face (mm)")
        ax.set_yticks([])
        ax.spines[["top", "left", "right"]].set_visible(False)
        fig.text(
            0.06,
            0.024,
            "External force channels, counterbalance and metrology require selection and calibration. Printed parts are for fit checks.",
            size=9,
        )
        pdf.savefig(fig)
        plt.close(fig)

        fig = figure(
            "Guide direction changes socket accuracy",
            "Four-axis CHD simulation  •  60,000 N·m/rad assumed bearing tilt stiffness  •  10 N transverse focus load",
        )
        ax = fig.add_axes([0.08, 0.48, 0.39, 0.35])
        theta = np.linspace(0, np.pi, 361)
        u = np.stack((np.cos(theta), np.sin(theta)), axis=1)
        f = fits["between_rays"]["fits"]["1"]

        def kval(v):
            return 1 / np.einsum("ij,jk,ik->i", u, matrix(v), u)

        band = np.array([kval(v) for v in f["vertices_yz_mm_n"]])
        ax.fill_between(
            np.degrees(theta),
            band.min(axis=0),
            band.max(axis=0),
            alpha=0.18,
            color=GREEN,
        )
        k = kval(f["nominal_yz_mm_n"])
        ax.plot(np.degrees(theta), k, color=GREEN)
        ax.scatter(
            np.arange(0, 181, 45), k[::90], color=BLUE, zorder=4, label="Training directions"
        )
        ax.axhline(150, color=ORANGE, ls="--", label="150 N/mm target")
        ax.legend(fontsize=8)
        ax.set(
            title="Weak direction between measured rays",
            ylabel="Directional stiffness (N/mm)",
            xlabel="Applied force azimuth (degrees)",
            xlim=(0, 180),
        )
        ax = fig.add_axes([0.57, 0.48, 0.37, 0.35])
        angles = sorted(set(r["rotation_deg"] for r in clock["samples"]))
        err = [
            max(r["max_lateral_mm"] for r in clock["samples"] if r["rotation_deg"] == a)
            for a in angles
        ]
        ax.plot(angles, err, color=BLUE, marker=".", ms=4)
        ax.axhline(0.25, color=ORANGE, ls="--", label="Socket limit")
        ax.scatter(
            [best],
            [err[angles.index(best)]],
            color=GREEN,
            zorder=4,
            label="Selected sample",
        )
        ax.set(
            title="Clocking the 90 / 240 N/mm example",
            xlabel="Rotation from starting support (degrees)",
            ylabel="Focus socket error (mm)",
        )
        ax.legend(fontsize=8)
        labels = [
            "Starting orientation",
            "Weak axis rotated 90°",
            f"Selected rotation +{best}°",
        ]
        data = []
        for label, r in zip(labels, reports.values(), strict=True):
            data.append(
                [
                    label,
                    "Completed" if r["inspection_passed"] else "Held",
                    f"{r['max_lateral_mm']:.4f}",
                    f"{r['max_guide_radial_n']:.2f}",
                    str(r["frames"]),
                ]
            )
        ta = fig.add_axes([0.07, 0.20, 0.86, 0.17])
        ta.axis("off")
        table = ta.table(
            cellText=data,
            colLabels=[
                "Fresh Claude / HMS trial",
                "Outcome",
                "Offset (mm)",
                "Guide force (N)",
                "Exposures",
            ],
            cellLoc="center",
            colWidths=[0.31, 0.15, 0.18, 0.20, 0.16],
            bbox=[0, 0, 1, 1],
        )
        table.auto_set_font_size(False)
        table.set_fontsize(10)
        maximum = max(r["max_lateral_mm"] for r in stress["samples"])
        fig.text(
            0.07,
            0.124,
            f"At +{best}° and the two adjacent 5° samples, 156 fitted-tensor insertions reached at most {maximum:.4f} mm.",
            fontsize=11,
        )
        fig.text(
            0.07,
            0.074,
            "The fitted matrices use synthetic bench readings. The camera uses a recorded Zeiss bead volume. Physical qualification is open.",
            fontsize=10,
        )
        fig.savefig(D / "directional-guide-results.png", dpi=135)
        pdf.savefig(fig)
        plt.close(fig)


if __name__ == "__main__":
    draw()
