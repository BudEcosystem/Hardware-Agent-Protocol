"""Size a trial Classical CAN cycle and enumerate electrical interfaces for the fitted arms."""

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "generated/post-mount"
DEST = ROOT / "chd-20/metrology/nmotion-host"


def frame_bound(identifier_bits, data_bytes):
    """Wire bits per error-free Classical data frame including three intermission bits."""
    if (
        identifier_bits not in (11, 29)
        or type(data_bytes) is not int
        or not 0 <= data_bytes <= 8
    ):
        raise ValueError("provide 11- or 29-bit arbitration and zero to eight bytes")
    # SOF, arbitration, control, data and 15-bit CRC are subject to bit stuffing.
    variable = (34 if identifier_bits == 11 else 54) + 8 * data_bytes
    fixed = 1 + 2 + 7 + 3  # CRC delimiter, ACK field, EOF and intermission
    return variable + fixed, variable + fixed + (variable - 1) // 4


def axis_count(path, actuator):
    with path.open(newline="") as src:
        found = [
            int(r["Quantity"]) for r in csv.DictReader(src) if r["Item"] == actuator
        ]
    if len(found) != 1 or found[0] < 1:
        raise ValueError("expected a single configured actuator BOM row")
    return found[0]


def write_csv(name, columns, rows):
    with (DEST / name).open("w", newline="") as out:
        w = csv.writer(out)
        w.writerow(columns)
        w.writerows(rows)


def generate():
    four = axis_count(ROOT / "chd-20/configured-arm-bom.csv", "CHD-20-100")
    six = axis_count(ROOT / "chd-25/six-axis-bom.csv", "CHD-25-100")
    timing = []
    for axes in (1, four, six):
        for bitrate in (500000, 1000000):
            for bits in (11, 29):
                lo, hi = frame_bound(bits, 8)
                for hz in (250, 500):
                    frames = 2 * axes
                    us = [b * frames * 1e6 / bitrate for b in (lo, hi)]
                    timing.append(
                        (
                            axes,
                            bitrate,
                            bits,
                            8,
                            frames,
                            hz,
                            *us,
                            round(1e6 / hz - us[1], 3),
                        )
                    )
    write_csv(
        "cycle-budget.csv",
        (
            "axes",
            "bitrate_bps",
            "identifier_bits",
            "data_bytes",
            "frames_per_cycle",
            "cycle_hz",
            "unstuffed_wire_us",
            "stuffing_bound_us",
            "remaining_us_at_bound",
        ),
        timing,
    )
    parts = [
        (
            "USB to CAN interface",
            "NMotion NLink",
            1,
            1,
            1,
            "USB powered. Confirm device, firmware and selected bus mode.",
        ),
        (
            "USB data cable",
            "Host to USB-C",
            1,
            1,
            1,
            "Select for host connector and installed length.",
        ),
        (
            "CAN trunk segment",
            "Twisted pair with suitable reference and shield per supplier",
            1,
            four,
            six,
            "One segment between each consecutive station, starting at NLink. Establish lengths, pass-through topology and mates.",
        ),
        (
            "CAN end termination",
            "Two electrical ends",
            2,
            2,
            2,
            "Count includes NLink switchable terminator when at end. Confirm distal termination implementation.",
        ),
        (
            "48 V supply",
            "Regulated supply assembly",
            1,
            1,
            1,
            "Rate from measured DC input and regeneration. Confirm drive limits, fusing and usable stop energy.",
        ),
        (
            "Actuator power branch",
            "Protected feed, return and joint mating connector",
            1,
            four,
            six,
            "Select plug, wire size, derating, protective device, and articulation allowance from the controlled CHD pinout and installation.",
        ),
        (
            "Joint data connection",
            "Drive-side CAN mating connection",
            1,
            four,
            six,
            "Logical connection count. Supplier connector may combine data and power.",
        ),
        (
            "Power isolation and retention",
            "Restrained installation stop chain",
            1,
            1,
            1,
            "Size from physical brake/retention design, feedback and measured loaded stops.",
        ),
    ]
    write_csv(
        "installation-bom.csv",
        (
            "Item",
            "Interface",
            "Single-joint quantity",
            "Four-axis quantity",
            "Six-axis quantity",
            "Selection and evidence needed",
        ),
        parts,
    )


def drawing():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch

    fig = plt.figure(figsize=(11.7, 8.3))
    fig.text(
        0.06,
        0.91,
        "CHD arm communications and 48 V distribution",
        weight="bold",
        size=20,
    )
    fig.text(
        0.06,
        0.86,
        "Four-axis installation   /   proposed topology and on-wire timing",
        size=12,
    )
    ax = fig.add_axes([0.04, 0.48, 0.92, 0.33])
    ax.axis("off")
    ax.set(xlim=(0, 12.5), ylim=(-0.2, 3))

    def box(x, y, w, label):
        ax.add_patch(
            FancyBboxPatch(
                (x, y),
                w,
                0.63,
                boxstyle="round,pad=0.04",
                lw=1.1,
                ec="#275354",
                fc="#edf5f3",
            )
        )
        ax.text(x + w / 2, y + 0.315, label, ha="center", va="center", size=10)

    box(0.35, 1.4, 1.35, "HMS host")
    box(2.6, 1.4, 1.35, "NLink")
    ax.plot([1.75, 2.55], [1.72] * 2, color="#265960")
    ax.text(2.14, 1.91, "USB", ha="center", size=9)
    box(0.35, 0, 3.6, "48 V supply and protected distribution")
    ax.plot([4, 11.6], [0.3] * 2, color="#ac5928")
    ax.text(6.3, 0.03, "One protected branch per joint", size=9)
    for i, x in enumerate([5.0, 7.0, 9.0, 11.0]):
        box(x, 1.4, 1.2, "Joint " + str(i + 1))
        ax.plot([3.99 if i == 0 else x - 0.76, x - 0.05], [1.72] * 2, color="#265960")
        ax.plot([x + 0.6, x + 0.6], [0.3, 1.35], color="#ac5928")
    ax.text(
        4, 2.44, "Classical CAN trunk with termination at both physical ends", size=10
    )
    ax.text(
        0.35,
        -0.18,
        "Power supply, mating connectors, retention and branch protection require installation-specific selection.",
        size=9,
    )
    with (DEST / "cycle-budget.csv").open() as f:
        rows = [
            r
            for r in csv.DictReader(f)
            if r["axes"] in ("4", "6")
            and r["identifier_bits"] == "29"
            and r["cycle_hz"] == "500"
        ]
    ax = fig.add_axes([0.07, 0.22, 0.85, 0.19])
    ax.axis("off")
    ax.table(
        cellText=[
            [
                r["axes"],
                f"{int(r['bitrate_bps']) / 1000:.0f} kbit/s",
                r["frames_per_cycle"],
                f"{float(r['unstuffed_wire_us']) / 1000:.3f}–{float(r['stuffing_bound_us']) / 1000:.3f} ms",
                f"{float(r['remaining_us_at_bound']) / 1000:+.3f} ms",
            ]
            for r in rows
        ],
        colLabels=[
            "Axes",
            "Bus rate",
            "Frames / cycle",
            "Error-free wire time",
            "2 ms budget left¹",
        ],
        cellLoc="left",
        colLoc="left",
        bbox=[0, 0, 1, 1],
    )
    fig.text(
        0.07,
        0.14,
        "¹ Allowance after the stuffing bound. Assumes one 8-byte command and one 8-byte feedback frame per joint.",
        size=10,
    )
    fig.text(
        0.07,
        0.095,
        "Actual CHD frame format, bus traffic, USB latency, faults and device response times require a physical trace.",
        size=10,
    )
    fig.savefig(DEST / "interface-review.pdf")
    plt.close(fig)


if __name__ == "__main__":
    generate()
    drawing()
