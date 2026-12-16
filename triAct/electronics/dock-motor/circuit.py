"""DM1 point-to-point terminals. For modules use the manufacturer's silkscreen."""

from pathlib import Path

P = Path(__file__).resolve().parent
PARTS, GATES = {}, []
V, G = "LOGIC_3V3", "MOTOR_0V"
POWER, WATCH, FIELD, CPU, HW = (
    "Power and motor",
    "Supervision and clock",
    "Request wiring",
    "Stroke control",
    "Independent inhibit",
)


def part(ref, mpn, group, pins, title=None):
    assert ref not in PARTS
    PARTS[ref] = dict(
        mpn=mpn,
        group=group,
        value=title or mpn,
        pins={str(n): pair for n, pair in pins.items()},
    )


def unit(ref, mpn, group, pairs):
    part(ref, mpn, group, dict(enumerate(pairs, 1)))


def two(ref, value, group, a, b):
    unit(ref, value, group, [("1", a), ("2", b)])


def dec(ref, group):
    two(ref, "100nF X7R 25V", group, V, G)


unit(
    "J1",
    "Phoenix MSTBA 2,5/2-G-5,08 (mates MSTB 2,5/2-ST-5,08)",
    POWER,
    [("12V", "IN_12"), ("0V", G)],
)
two("F1", "Littelfuse 0218.315MXP T315mA plus holder", POWER, "IN_12", "FUSED")
two("S1", "Local maintained DC disconnect 12V / 1A or greater", POWER, "FUSED", "SW12")
unit("D1", "1N5819", POWER, [("K", "SAFE_12"), ("A", "SW12")])
two("C1", "100uF 25V aluminium + to rail", POWER, "SAFE_12", G)
unit(
    "U1",
    "Pololu 2832 D24V10F6",
    POWER,
    [("VIN", "SAFE_12"), ("GND", G), ("VOUT", "VM6"), ("SHDN", "-"), ("PG", "VM_OK")],
)
two("C2", "100uF 16V aluminium + to rail", POWER, "VM6", G)
two("C3", "100nF X7R 25V", POWER, "VM6", G)
unit("U2", "ST L7805CV", POWER, [("IN", "SAFE_12"), ("GND", G), ("OUT", "REG5")])
two("C4", "330nF X7R 25V", POWER, "SAFE_12", G)
two("C5", "100nF X7R 25V", POWER, "REG5", G)
unit("D2", "1N5819", POWER, [("K", "VSYS"), ("A", "REG5")])
# Drawing uses silk names, sequential CAD numbers are local terminal IDs.
unit(
    "U3",
    "Pololu 2130 md17a with AISEN trace cut",
    POWER,
    [
        ("GND", G),
        ("VIN", "VM6"),
        ("B1OUT", "-"),
        ("B2OUT", "-"),
        ("A2OUT", "M_HOME"),
        ("A1OUT", "DRIVE_A1"),
        ("AISEN", "A_SENSE"),
        ("BISEN", "-"),
        ("nFLT", "DRV_OK"),
        ("nSLP", "-"),
        ("A1IN", "Q_SEAT"),
        ("A2IN", "Q_HOME"),
        ("B2IN", G),
        ("B1IN", G),
        ("VMM", "VMM_DRIVE"),
        ("GND", G),
    ],
)
two("R1", "Yageo RC1206FR-071R5L 1.50 ohm 1% 0.25W", POWER, "A_SENSE", G)
unit("J3", "Molex Micro-Fit 3.0 43650-0200", POWER, [("1", "M_SEAT"), ("2", "M_HOME")])
unit(
    "J4",
    "Molex Micro-Fit 3.0 43645-0200 + 2x 43030-0007",
    POWER,
    [("1", "M_SEAT"), ("2", "M_HOME")],
)
unit(
    "M1",
    "Retained Pololu 2367 6V MP100:1",
    POWER,
    [("seat + test", "M_SEAT"), ("home + test", "M_HOME")],
)
two("C6", "100nF X7R 25V directly at brush tabs", POWER, "M_SEAT", "M_HOME")
unit(
    "U4",
    "TLV6700DDCR",
    WATCH,
    [
        ("OUTA", "VM_OK"),
        ("GND", G),
        ("INA+", "VM_LOW"),
        ("INB-", "VM_HIGH"),
        ("VDD", V),
        ("OUTB", "VM_OK"),
    ],
)
for ref, val, a, b in [
    ("R2", "124k", "VMM_DRIVE", "VM_LOW"),
    ("R3", "10.0k", "VM_LOW", G),
    ("R4", "154k", "VMM_DRIVE", "VM_HIGH"),
    ("R5", "10.0k", "VM_HIGH", G),
    ("R6", "10k", V, "VM_OK"),
    ("R7", "10k", V, "DRV_OK"),
]:
    two(ref, val + " 1%", WATCH, a, b)
dec("C7", WATCH)
unit(
    "U5",
    "LTC6993CS6-1#TRMPBF",
    WATCH,
    [
        ("TRIG", "ANY_REQ"),
        ("GND", G),
        ("SET", "T_SET"),
        ("DIV", "DIV7"),
        ("V+", V),
        ("OUT", "WINDOW"),
    ],
)
two("R8", "249k 0.1% 25ppm", WATCH, "T_SET", G)
two("R9", "1.00M 1%", WATCH, V, "DIV7")
two("R10", "887k 1%", WATCH, "DIV7", G)
dec("C8", WATCH)
channels = ["RUN_OK", "SEAT_REQ", "HOME_REQ", "MORE_SEAT", "MORE_HOME"]
pairs = []
for i, signal in enumerate(channels, 1):
    supply = "SEND_" + str(i)
    two("R" + str(9 + 2 * i), "100 ohm 1%", FIELD, V, supply)
    two("R" + str(10 + 2 * i), "4.70k 1%", FIELD, signal, G)
    pairs.extend([("send " + str(i), supply), ("return " + str(i), signal)])
unit("J2", "Phoenix MSTBA 2,5/10-G-5,08 + MSTB 2,5/10-ST-5,08", FIELD, pairs)
# First-generation Pico physical header numbers. Unused pins intentionally open.
gp = {
    2: "RUN_OK",
    3: "SEAT_REQ",
    4: "HOME_REQ",
    5: "MORE_SEAT",
    6: "MORE_HOME",
    7: "VM_OK",
    8: "DRV_OK",
    9: "WINDOW",
    10: "ACTIVE",
    11: "FIRE_SEAT",
    12: "FIRE_HOME",
    13: "Q_SEAT",
    14: "Q_HOME",
}
pins = {}
for n, idx in enumerate(
    [
        0,
        1,
        None,
        2,
        3,
        4,
        5,
        None,
        6,
        7,
        8,
        9,
        None,
        10,
        11,
        12,
        13,
        None,
        14,
        15,
        16,
        17,
        None,
        18,
        19,
        20,
        21,
        None,
        22,
    ],
    1,
):
    pins[n] = ("GND", G) if idx is None else ("GP" + str(idx), gp.get(idx, "-"))
for n, f, net in [
    (30, "RUN", "-"),
    (31, "GP26", "-"),
    (32, "GP27", "-"),
    (33, "AGND", G),
    (34, "GP28", "-"),
    (35, "ADC_VREF", "-"),
    (36, "3V3_OUT", V),
    (37, "3V3_EN", "-"),
    (38, "GND", G),
    (39, "VSYS", "VSYS"),
    (40, "VBUS", "-"),
]:
    pins[n] = (f, net)
part("U6", "Raspberry Pi Pico H SC0917", CPU, pins)
for i, net in enumerate(["ACTIVE", "FIRE_SEAT", "FIRE_HOME", "Q_SEAT", "Q_HOME"], 21):
    two("R" + str(i), "10k 1%", CPU, net, G)


# SN74HC08 and SN74HC32 standard quad two-input DIP pinout.
def quad(ref, mpn, op, signals):
    mapping = {7: ("GND", G), 14: ("VCC", V)}
    for i, (nums, io) in enumerate(
        zip([(1, 2, 3), (4, 5, 6), (9, 10, 8), (12, 13, 11)], signals, strict=True), 1
    ):
        a, b, y = io
        for n, pin, net in zip(nums, ["A", "B", "Y"], io, strict=True):
            mapping[n] = (pin + str(i), net)
        if y != "-":
            GATES.append((ref, op, y, a, b))
    part(ref, mpn, HW, mapping)


quad(
    "U7",
    "SN74HC32N",
    "OR",
    [("SEAT_REQ", "HOME_REQ", "ANY_REQ"), (G, G, "-"), (G, G, "-"), (G, G, "-")],
)
inv = {7: ("GND", G), 14: ("VCC", V)}
for (a, y), src, dst in zip(
    [(1, 2), (3, 4), (5, 6), (9, 8), (11, 10), (13, 12)],
    ["SEAT_REQ", "HOME_REQ", G, G, G, G],
    ["NO_SEAT", "NO_HOME", "-", "-", "-", "-"],
    strict=True,
):
    inv[a] = ("IN" + str(a), src)
    inv[y] = ("Y" + str(y), dst)
    if dst != "-":
        GATES.append(("U8", "INV", dst, src))
part("U8", "SN74HC14N", HW, inv)
quad(
    "U9",
    "SN74HC08N",
    "AND",
    [
        ("RUN_OK", "VM_OK", "POWER_PERMIT"),
        ("DRV_OK", "WINDOW", "TIME_PERMIT"),
        ("POWER_PERMIT", "TIME_PERMIT", "PRE_OK"),
        ("PRE_OK", "ACTIVE", "MOTOR_OK"),
    ],
)
quad(
    "U10",
    "SN74HC08N",
    "AND",
    [
        ("SEAT_REQ", "NO_HOME", "SEAT_ONLY"),
        ("HOME_REQ", "NO_SEAT", "HOME_ONLY"),
        ("SEAT_ONLY", "MORE_SEAT", "SEAT_ALLOWED"),
        ("HOME_ONLY", "MORE_HOME", "HOME_ALLOWED"),
    ],
)
quad(
    "U11",
    "SN74HC08N",
    "AND",
    [
        ("MOTOR_OK", "SEAT_ALLOWED", "NCLR_SEAT"),
        ("MOTOR_OK", "HOME_ALLOWED", "NCLR_HOME"),
        (G, G, "-"),
        (G, G, "-"),
    ],
)
unit(
    "U12",
    "SN74HC74N",
    HW,
    [
        ("1nCLR", "NCLR_SEAT"),
        ("1D", V),
        ("1CLK", "FIRE_SEAT"),
        ("1nPRE", V),
        ("1Q", "Q_SEAT"),
        ("1nQ", "-"),
        ("GND", G),
        ("2nQ", "-"),
        ("2Q", "Q_HOME"),
        ("2nPRE", V),
        ("2CLK", "FIRE_HOME"),
        ("2D", V),
        ("2nCLR", "NCLR_HOME"),
        ("VCC", V),
    ],
)
for i in range(7, 13):
    dec("C" + str(i + 2), HW)
# Release logic only after the 3.3 V domain itself has passed its reset interval.
unit(
    "U13",
    "TPS3808G33DBVR",
    WATCH,
    [
        ("nRESET", "VM_OK"),
        ("GND", G),
        ("nMR", V),
        ("CT", "-"),
        ("SENSE", V),
        ("VDD", V),
    ],
)
dec("C15", WATCH)
# X1 is an off-board plug-to-bare-pair interface. PS1 includes its P1J plug.
unit(
    "PS1",
    "Mean Well GST18A12-P1J plus local IEC mains cord",
    POWER,
    [("P1J centre", "ADAPTER_12"), ("P1J shell", "ADAPTER_RTN")],
)
unit(
    "X1",
    "Adafruit 368 2.1mm barrel jack to terminal adapter",
    POWER,
    [
        ("centre", "ADAPTER_12"),
        ("sleeve", "ADAPTER_RTN"),
        ("plus", "IN_12"),
        ("minus", G),
    ],
)

two("L1", "Bourns RLB1314-102KL 1mH 0.31A", POWER, "DRIVE_A1", "LIMITED_A1")

two("R26", "Yageo RC2512FR-073R3L 3.3 ohm 1% 1W", POWER, "LIMITED_A1", "M_SEAT")
