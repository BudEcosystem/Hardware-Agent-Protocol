"""Draw the electrical architecture and its open installation interfaces."""

from matplotlib import pyplot as plt
from matplotlib.patches import FancyBboxPatch


def draw_interconnect(path, power_rows, can_rows):
    """Six-axis harness interconnect, using the cabinet and cable schedules."""
    fig, ax = plt.subplots(figsize=(11.69, 8.27))
    fig.subplots_adjust(0, 0, 1, 1)
    ax.set(xlim=(0, 12), ylim=(0, 8.5))
    ax.axis("off")
    ink, blue = "#223942", "#156579"

    def label(x, y, value, size=10, **kw):
        ax.text(x, y, value, va="center", fontsize=size, color=ink, **kw)

    label(0.5, 7.98, "Six-axis arm interconnect", 23, weight="bold")
    label(0.5, 7.56, "CHD-25-100  /  48 V nominal  /  Six protected branches and one CAN trunk", 12)
    label(0.5, 6.99, "Cabinet side", 12, weight="bold")
    label(3.01, 6.99, "X1 feed-through", 12, weight="bold")
    label(5.12, 6.99, "Arm side", 12, weight="bold")
    for i, row in enumerate(power_rows):
        y = 6.62 - i * 0.355
        color = "#904d2e" if row["wire reference"].endswith("+") else "#445765"
        label(0.5, y, row["panel side"].capitalize())
        ax.plot([2.01, 3.12], [y, y], color=color, linewidth=1.1)
        label(3.22, y, row["terminal"], family="monospace")
        ax.plot([3.94, 5.0], [y, y], color=color, linewidth=1.1)
        label(5.12, y, row["arm side"])
        label(6.53, y, row["wire reference"], family="monospace")
    label(7.45, 6.99, "Cabinet design inputs still required", 12, weight="bold")
    for y, value in [
        (6.51, "Drive-side connector and cavity drawing"),
        (6.08, "DC input envelope, inrush and returned energy"),
        (5.65, "Supply and six branch protection selections"),
        (5.22, "Verified local stop and gravity retention"),
        (4.79, "Flex lengths, conductor sizes and shielding"),
        (4.36, "Cabinet bonding, cooling and entry details"),
    ]:
        label(7.45, y, value, 10)
    label(7.45, 3.60, "X1 carries individual feeds and returns.", 10)
    label(7.45, 3.27, "See tray-layout.pdf and x1-wiring.csv.", 10)
    label(0.5, 2.19, "CAN communication", 12, weight="bold")
    xs = [0.88 + i * 1.69 for i in range(7)]
    trunk = [row for row in can_rows if row["function"] == "CAN_H"]
    assert len(trunk) == 6
    previous = "NLink"
    for axis, row in enumerate(trunk, 1):
        assert row["from"] == previous and row["to"] == f"J{axis} trunk station"
        segment = row["wire reference"].split()[0]
        assert any(r["wire reference"] == segment + " CAN_L" and
                   (r["from"], r["to"]) == (previous, row["to"]) for r in can_rows)
        a, b = xs[axis - 1], xs[axis]
        ax.plot([a + 0.31, b - 0.31], [1.60, 1.60], color=blue, linewidth=1)
        ax.plot([a + 0.31, b - 0.31], [1.54, 1.54], color=blue, linewidth=1)
        label((a + b) / 2, 1.80, segment, 9, ha="center")
        label(b, 1.57, row["to"].split()[0], 11, weight="bold", ha="center")
        previous = row["to"]
    label(xs[0], 1.57, "NLink", 11, weight="bold", ha="center")
    label(0.5, 1.03, "Each segment carries CAN_H and CAN_L. Confirm pass-through, reference and termination at both electrical ends.", 10)
    label(0.5, 0.56, "Logical connection drawing. Obtain the controlled actuator pinout before making drive cables.", 10)
    fig.savefig(path)
    plt.close(fig)


def draw(path):
    fig, ax = plt.subplots(figsize=(11.69, 8.27))
    fig.subplots_adjust(0, 0, 1, 1)
    ax.set_xlim(0, 12)
    ax.set_ylim(0, 8.5)
    ax.axis("off")

    def box(x, y, w, h, label, color):
        ax.add_patch(
            FancyBboxPatch(
                (x, y),
                w,
                h,
                boxstyle="round,pad=0.018,rounding_size=.045",
                facecolor=color,
                edgecolor="#546771",
                lw=0.85,
            )
        )
        ax.text(
            x + w / 2,
            y + h / 2,
            label,
            ha="center",
            va="center",
            fontsize=10,
            linespacing=1.35,
        )

    def line(x1, y1, x2, y2):
        ax.annotate(
            "",
            xy=(x2, y2),
            xytext=(x1, y1),
            arrowprops=dict(arrowstyle="->", color="#374b54", lw=1.3),
        )

    ax.text(0.5, 7.94, "TriAct arm electrical architecture", fontsize=24)
    ax.text(
        0.5,
        7.53,
        "Four or six integrated NAxis joints and an independent four-knob microscope readout",
        fontsize=12,
    )

    def heading(y, text):
        ax.text(0.5, y, text, fontsize=13, weight="bold", color="#234453")

    heading(6.94, "Motion command and joint telemetry")
    for x, w, s in [
        (0.5, 2, "HMS host"),
        (3.25, 2.15, "NLink\nUSB to CAN"),
        (
            6.18,
            5.25,
            "Linear CAN trunk to J1 … J4 or J6\nTerminations at the two electrical ends",
        ),
    ]:
        box(x, 5.86, w, 0.73, s, "#e1eff4")
    line(2.53, 6.22, 3.23, 6.22)
    line(5.42, 6.22, 6.16, 6.22)
    heading(5.36, "Drive power and retention")
    for x, w, s in [
        (0.5, 2.12, "48 V DC supply"),
        (3.25, 3.18, "Isolation, protected branches\nand return distribution"),
        (
            7.12,
            4.31,
            "One feed and return per joint\nPurchased motor driver inside each CHD",
        ),
    ]:
        box(x, 4.29, w, 0.76, s, "#f5ebd9")
    line(2.65, 4.67, 3.23, 4.67)
    line(6.46, 4.67, 7.1, 4.67)
    ax.text(
        0.52,
        3.94,
        "Cabinet engineering includes regenerated energy absorption, protective bonding, local stop and power-loss holding.",
        fontsize=10,
    )
    ax.text(
        0.52,
        3.65,
        "Confirm approved drive mates, pinout, DC operating envelope and stopping behavior with the ordered drive revision.",
        fontsize=10,
    )
    heading(3.04, "Independent microscope dial feedback")
    for x, w, s in [
        (0.5, 2.05, "4 magnetic heads\nOne per knob"),
        (3.06, 2.45, "1 reader panel\n4 independent lanes"),
        (6.07, 2.22, "4 Pico bridges\nOne per head"),
        (8.89, 2.54, "USB data to host\n4 reader identities"),
    ]:
        box(x, 1.98, w, 0.77, s, "#e1efe8")
    line(2.58, 2.36, 3.03, 2.36)
    line(5.54, 2.36, 6.05, 2.36)
    line(8.32, 2.36, 8.87, 2.36)
    ax.text(
        0.5,
        1.46,
        "The loom schedule maps all 24 signal paths by connector and pin. Reader power comes from the USB bridges.",
        fontsize=10,
    )
    ax.text(
        0.5,
        1.12,
        "The separate CHD-20 watchdog fixture exposes a 3.3 V bench permission output. Its drive-side interface needs validation.",
        fontsize=10,
    )
    ax.text(
        0.5,
        0.45,
        "Functional interconnections only. The project still requires a site-specific cabinet circuit and restrained powered testing.",
        fontsize=9,
        color="#49616b",
    )
    fig.savefig(path)
    plt.close(fig)
