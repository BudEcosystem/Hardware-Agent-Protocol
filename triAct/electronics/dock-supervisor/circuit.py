"""DS1 physical components and linked field interfaces for one positive dock."""

from pathlib import Path
from collections import Counter, defaultdict

P = Path(__file__).resolve().parent
V, G, F = "DS_3V3", "DS_0", "DS_5"
PARTS = {}
GATES = []
counts = Counter()
banks = defaultdict(list)


def add(kind, mpn, area, pins, label=None):
    counts[kind] += 1
    ref = kind + str(counts[kind])
    PARTS[ref] = dict(
        mpn=mpn,
        group=area,
        value=label or mpn,
        pins={str(k): v for k, v in pins.items()},
    )
    return ref


def module(kind, mpn, area, ordered):
    return add(kind, mpn, area, dict(enumerate(ordered, 1)))


def two(kind, value, area, a, b):
    return module(kind, value, area, [("1", a), ("2", b)])


def res(value, a, b, area):
    return two("R", value, area, a, b)


def cap(value, a, b, area):
    return two("C", value, area, a, b)


def header(value, area, ordered):
    return module("J", value, area, [(str(i), n) for i, n in enumerate(ordered, 1)])


def supply(area, name):
    plus = name + "_12"
    minus = name + "_G"
    feed = name + "_5V_FUSED"
    two("F", "Littelfuse 0218.500MXP T500mA and holder", area, F, feed)
    add(
        "PS",
        "Traco TMR 1-0512 SIP",
        area,
        {1: ("-VIN", G), 2: ("+VIN", feed), 4: ("+OUT", plus), 6: ("-OUT", minus)},
    )
    cap("4.7uF X7R 25V", feed, G, area)
    cap("1uF X7R 25V", plus, minus, area)
    return plus, minus


def divider(area, top, bottom, net, a, b):
    res(a, top, net, area)
    res(b, net, bottom, area)


def diode(area, src, dst):
    return module("D", "1N5819", area, [("K", dst), ("A", src)])


LOGIC = "Hard gating"
gate_defs = dict(
    AND=("SN74HC08N", [(1, 2, 3), (4, 5, 6), (9, 10, 8), (12, 13, 11)]),
    OR=("SN74HC32N", [(1, 2, 3), (4, 5, 6), (9, 10, 8), (12, 13, 11)]),
    INV=("SN74HC14N", [(1, 2), (3, 4), (5, 6), (9, 8), (11, 10), (13, 12)]),
)


def gate(op, dst, *sources):
    pkg, pinmap = gate_defs[op]
    bank = banks[op]
    if not bank or bank[-1][1] >= len(pinmap):
        ref = add("U", pkg, LOGIC, {7: ("GND", G), 14: ("VCC", V)})
        cap("100nF X7R 25V", V, G, LOGIC)
        bank.append([ref, 0])
    ref, i = bank[-1]
    bank[-1][1] += 1
    nn = pinmap[i]
    for pin, net in zip(nn, (*sources, dst), strict=True):
        PARTS[ref]["pins"][str(pin)] = (
            "Y" + str(i + 1) if pin == nn[-1] else "IN" + str(pin),
            net,
        )
    GATES.append((ref, op, dst, *sources))
    return dst


def combine(op, out, *ins):
    a = ins[0]
    for i, b in enumerate(ins[1:], 1):
        a = gate(op, out if i == len(ins) - 1 else out + "_" + str(i), a, b)
    return a


def inv(net):
    return gate("INV", "N_" + net, net)


def opto(area, enabled, plus, minus, out):
    # Positive window releases the gate and energizes a light source. Open collector
    # in local logic domain is inverted for a positive proof, including on power loss.
    res("10k 1%", plus, enabled, area)
    add(
        "Q",
        "2N7000 onsemi GDS TO-92",
        area,
        {1: ("S", minus), 2: ("G", enabled), 3: ("D", out + "_K")},
    )
    res("1.80k 1%", plus, out + "_A", area)
    module(
        "U",
        "Vishay VO617A-4 DIP4",
        area,
        [("A", out + "_A"), ("K", out + "_K"), ("E", G), ("C", out + "_NC")],
    )
    res("10k 1%", V, out + "_NC", area)
    gate("INV", out, out + "_NC")


def window(area, plus, minus, sense, out, low, high):
    lo, hi = out + "_LO", out + "_HI"
    divider(area, plus, minus, lo, *low)
    divider(area, plus, minus, hi, *high)
    # dual comparator, SOIC-8/TLV1702, collector outputs tied
    module(
        "U",
        "TI TLV1702AIDR",
        area,
        [
            ("OUTA", out + "_W"),
            ("INA-", lo),
            ("INA+", sense),
            ("V-", minus),
            ("INB+", hi),
            ("INB-", sense),
            ("OUTB", out + "_W"),
            ("V+", plus),
        ],
    )
    cap("100nF X7R 25V", plus, minus, area)
    opto(area, out + "_W", plus, minus, out)


A = "Controller"
header("Dedicated regulated 5V 2A SELV, keyed", A, ["MAIN5", G])
two("F", "Littelfuse 0218001.MXP T1A and holder", A, "MAIN5", F)
diode(A, F, "VSYS")
cap("47uF 16V", F, G, A)
# Separate 5V monitor prevents USB-only power retaining grants.
module(
    "U",
    "TPS3808G50DBVR",
    A,
    [("nRESET", "PG"), ("GND", G), ("nMR", V), ("CT", "-"), ("SENSE", F), ("VDD", F)],
)
module(
    "U",
    "TPS3808G33DBVR",
    A,
    [("nRESET", "PG"), ("GND", G), ("nMR", V), ("CT", "-"), ("SENSE", V), ("VDD", V)],
)
res("10k 1%", V, "PG", A)
cap("100nF X7R 25V", F, G, A)
cap("100nF X7R 25V", V, G, A)
module(
    "U",
    "LTC6993CS6-2#TRMPBF rising retriggerable",
    A,
    [
        ("TRIG", "HOST_TICK"),
        ("GND", G),
        ("SET", "WDSET"),
        ("DIV", "WDIV"),
        ("V+", V),
        ("OUT", "HOST_LIVE"),
    ],
)
# code 5 = 32768. Rset 150k => 98.304ms max ~101ms.
res("150k 0.1%", "WDSET", G, A)
divider(A, V, G, "WDIV", "1.00M 1%", "523k 1%")
cap("100nF X7R 25V", V, G, A)
header("Service key maintained and independent new ARM push", A, [V, "KEY", V, "ARM"])
res("10k 1%", "KEY", G, A)
res("10k 1%", "ARM", G, A)
names = ["XA", "XB", "EA", "EB", "RUN", "SEAT", "HOME", "MS", "MH", "HEALTH"]
gp = {i: "CMD_" + n for i, n in enumerate(names)}
gp.update(
    {
        10: "HOST_TICK",
        11: "KEY",
        12: "ARM",
        13: "SR_LOAD",
        14: "SR_CLK",
        15: "SR_DATA",
        16: "PG",
    }
)
for gpnum in list(range(10)) + [10, 13, 14]:
    res("10k 1%", gp[gpnum], G, A)
pin_map = {}
for pin, num in enumerate(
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
    pin_map[pin] = ("GND", G) if num is None else ("GP" + str(num), gp.get(num, "-"))
for n, f, net in [
    (30, "RUN", "-"),
    (31, "GP26", "-"),
    (32, "GP27", "-"),
    (33, "AGND", G),
    (34, "GP28", "-"),
    (35, "ADCREF", "-"),
    (36, "3V3_OUT", V),
    (37, "3V3_EN", "-"),
    (38, "GND", G),
    (39, "VSYS", "VSYS"),
    (40, "VBUS", "-"),
]:
    pin_map[n] = (f, net)
add("U", "Raspberry Pi Pico H SC0917", A, pin_map)
rails = ["X_OFF", "Y_OFF", "EXT_OFF", "CND_OFF"]
mirrors = ["XA", "XB", "EA", "EB"]
for n in rails:
    area = "Rail " + n
    plus, minus = supply(area, n)
    sense = n + "_SENSE"
    res("100k 1%", plus, sense, area)
    res("10k 1%", sense, minus, area)
    header("Keyed insulated dedicated Kelvin pair " + n, area, [sense, minus])
    # Series element must live AT load, after both wires, before the actual motor land.
    res("10.0k 1% EOL at load", sense, n + "_LOAD_PLUS", area)
    header("Load-land witness " + n, area, [n + "_LOAD_PLUS", minus])
    window(area, plus, minus, sense, n, ("301k 1%", "10k 1%"), ("140k 1%", "10k 1%"))
for n in mirrors:
    area = "Mirror " + n
    plus, minus = supply(area, "M_" + n)
    sense = n + "_SENSE"
    res("2.70k 1%", plus, sense, area)
    header("Dedicated insulated mirror pair " + n, area, [sense, minus])
    res("1.00k 1% EOL at J5", sense, n + "_J5COM", area)
    res("10.0k 1% across NC at J5", n + "_J5COM", minus, area)
    header("Interposer J5 NC relay 11/12 " + n, area, [n + "_J5COM", minus])
    window(
        area,
        plus,
        minus,
        sense,
        n + "_RETURN",
        ("39k 1%", "10k 1%"),
        ("20k 1%", "10k 1%"),
    )
    window(
        area,
        plus,
        minus,
        sense,
        n + "_PICK",
        ("3.3k 1%", "10k 1%"),
        ("1.8k 1%", "10k 1%"),
    )
area = "Dock reader"
plus, minus = supply(area, "DR")
# Actual live reader reference remains bonded ONLY to this isolated analogue domain.
reader = ["SEATED", "CLEAR", "RETRACT", "AWAY"]
header("Dock reader J3.1..5", area, [minus] + [x + "_12" for x in reader])
header("Dock reader J1 supply tap", area, ["READER_VIN", minus])
for n in reader:
    divider(area, n + "_12", minus, n + "_S", "1.21M 1%", "402k 1%")
divider(area, plus, minus, "DR_THRESH", "56.2k 1%", "10.0k 1%")
parts = [(x + "_S", "DR_THRESH", x + "_W") for x in reader]
p = {3: ("V+", plus), 12: ("V-", minus)}
for (a, b, y), (x, r, o) in zip(
    [(5, 4, 2), (7, 6, 1), (9, 8, 14), (11, 10, 13)], parts, strict=True
):
    p[a] = ("IN+", x)
    p[b] = ("IN-", r)
    p[y] = ("OUT", o)
add("U", "TI TLV1704AIPWR", area, p)
cap("100nF X7R 25V", plus, minus, area)
for n in reader:
    opto(area, n + "_W", plus, minus, n)
# Fixed absolute window, not ratiometric to either monitored reader or iso12.
module(
    "U",
    "TI LM4040AIZ-2.5/NOPB TO92",
    area,
    [("NC", "-"), ("K", "REF2V5"), ("A", minus)],
)
res("4.70k 1%", plus, "REF2V5", area)
# Separate 11.52 and 12.45 V nominal thresholds relative to the fixed 2.500 V reference.
divider(area, "READER_VIN", minus, "RV_LOW", "1.45M 0.1%", "402k 0.1%")
divider(area, "READER_VIN", minus, "RV_HIGH", "1.60M 0.1%", "402k 0.1%")
module(
    "U",
    "TI TLV1702AIDR",
    area,
    [
        ("OA", "READER_W"),
        ("A-", "REF2V5"),
        ("A+", "RV_LOW"),
        ("V-", minus),
        ("B+", "REF2V5"),
        ("B-", "RV_HIGH"),
        ("OB", "READER_W"),
        ("V+", plus),
    ],
)
cap("100nF X7R 25V", plus, minus, area)
opto(area, "READER_W", plus, minus, "READER_OK")
area = "Loader witnesses"
loader = [
    "X_CLEAR",
    "X_STAGE",
    "X_CASS",
    "CLIP_C",
    "CLIP_O",
    "GATE_C",
    "GATE_O",
    "Z_LOCK",
    "Z_FREE",
    "FOCUS_PARK",
    "CHAIN",
    "LOADER_OK",
]
header(
    "Loader HK witness loom",
    area,
    ["LOAD_3V3", "LOAD_G"] + [n + "_RAW" for n in loader[:-1]],
)
for i in range(3):
    inp = loader[4 * i : 4 * i + 4]
    p = {
        1: ("VCC1", "LOAD_3V3"),
        2: ("GND1", "LOAD_G"),
        7: ("NC", "-"),
        8: ("GND1", "LOAD_G"),
        9: ("GND2", G),
        10: ("EN2", V),
        15: ("GND2", G),
        16: ("VCC2", V),
    }
    for j, n in enumerate(inp):
        p[3 + j] = ("IN" + str(j), "LOAD_3V3" if n == "LOADER_OK" else n + "_RAW")
        p[14 - j] = ("OUT" + str(j), n)
        if n != "LOADER_OK":
            res("100k 1%", n + "_RAW", "LOAD_G", area)
    add("U", "ISO7740FDW default low", area, p)
    cap("100nF X7R 25V", "LOAD_3V3", "LOAD_G", area)
    cap("100nF X7R 25V", V, G, area)


def AND(out, *args):
    return combine("AND", out, *args)


def OR(out, *args):
    return combine("OR", out, *args)


base = AND(
    "BASE", "PG", "HOST_LIVE", "KEY", "CMD_HEALTH", "READER_OK", "LOADER_OK", "CHAIN"
)
retracted = AND("RET_OK", "CLEAR", "RETRACT", inv("SEATED"), inv("AWAY"))
seated = AND("SEAT_OK", "SEATED", "AWAY", inv("CLEAR"), inv("RETRACT"))
moving = AND("TRAVEL_OK", "CLEAR", "AWAY", "N_SEATED", "N_RETRACT")
moreseat = OR("MORE_SEAT", retracted, moving)
morehome = OR("MORE_HOME", seated, moving)
stowed = AND(
    "STOWED",
    "X_CLEAR",
    inv("X_STAGE"),
    inv("X_CASS"),
    "CLIP_C",
    inv("CLIP_O"),
    "GATE_C",
    inv("GATE_O"),
    "Z_LOCK",
    inv("Z_FREE"),
)
neutral = AND("ALL_DEAD", *rails)
returned = AND("ALL_RETURN", *[n + "_RETURN" for n in mirrors])
none = inv(OR("GROUP_CMD", "CMD_XA", "CMD_XB", "CMD_EA", "CMD_EB"))
validpose = OR("POSE_VALID", retracted, seated, moving)
pin = AND("PIN_RAW", base, validpose, stowed, "FOCUS_PARK", neutral, returned, none)
no_pin = inv(OR("PIN_CMD", "CMD_RUN", "CMD_SEAT", "CMD_HOME"))
xy = AND(
    "XY_RAW",
    base,
    stowed,
    retracted,
    "EXT_OFF",
    "EA_RETURN",
    "EB_RETURN",
    no_pin,
    inv(OR("ECMD", "CMD_EA", "CMD_EB")),
)
ext = AND(
    "EXT_RAW",
    base,
    seated,
    "FOCUS_PARK",
    "X_OFF",
    "Y_OFF",
    "CND_OFF",
    "XA_RETURN",
    "XB_RETURN",
    no_pin,
    inv(OR("XCMD", "CMD_XA", "CMD_XB")),
)
# A raw prerequisite opening consumes the selected group's hardware latch.
# A restored contact cannot re-energize the bank under a held request.
module(
    "U",
    "SN74HC74N",
    LOGIC,
    [
        ("1nCLR", xy),
        ("1D", V),
        ("1CLK", "CMD_XA"),
        ("1nPRE", V),
        ("1Q", "XY_LATCH"),
        ("1nQ", "-"),
        ("GND", G),
        ("2nQ", "-"),
        ("2Q", "EXT_LATCH"),
        ("2nPRE", V),
        ("2CLK", "CMD_EA"),
        ("2D", V),
        ("2nCLR", ext),
        ("VCC", V),
    ],
)
cap("100nF X7R 25V", V, G, LOGIC)
xy = AND("XY_SELECTED", xy, "XY_LATCH")
ext = AND("EXT_SELECTED", ext, "EXT_LATCH")
perm = {
    "XA": xy,
    "XB": xy,
    "EA": ext,
    "EB": ext,
    "RUN": pin,
    "SEAT": AND("CAN_SEAT", pin, moreseat, inv("CMD_HOME")),
    "HOME": AND("CAN_HOME", pin, morehome, inv("CMD_SEAT")),
    "MS": AND("MS_RAW", pin, moreseat),
    "MH": AND("MH_RAW", pin, morehome),
    "HEALTH": base,
}
area = "Isolated outputs"
for name in names:
    decision = (
        base if name == "HEALTH" else AND("GO_" + name, "CMD_" + name, perm[name])
    )
    add(
        "Q",
        "AOS AO3400A SOT23",
        area,
        {1: ("G", decision), 2: ("S", G), 3: ("D", "LED_K_" + name)},
    )
    res("100k 1%", decision, G, area)
    res("560 ohm 1%", F, "LED_A_" + name, area)
    module(
        "K",
        "Panasonic AQY212EH 1 Form A",
        area,
        [
            ("A", "LED_A_" + name),
            ("K", "LED_K_" + name),
            ("T1", "SW1_" + name),
            ("T2", "SW2_" + name),
        ],
    )


def flatten(items):
    return [p for item in items for p in item]


header(
    "DS to interposer J4.1..10",
    area,
    flatten([("SW1_" + n, "SW2_" + n) for n in mirrors])
    + ["HEALTH_PILOT", "SW2_HEALTH"],
)
res("2.20k 1% J4 far end", "HEALTH_PILOT", "SW1_HEALTH", area)
header("Interposer J5.9-10 feedback cable end", area, ["PILOT_A", "PILOT_B"])
res("2.20k 1% J5 far end", "PILOT_A", "PILOT_B", area)
header(
    "Dock-motor J2.1..10",
    area,
    flatten([("SW1_" + n, "SW2_" + n) for n in ("RUN", "SEAT", "HOME", "MS", "MH")]),
)
# Parallel input chains: D0..D7; the MCU samples QH (D7 first).
inputs = (
    reader
    + ["READER_OK"]
    + rails
    + [n + "_RETURN" for n in mirrors]
    + [n + "_PICK" for n in mirrors]
    + loader
)
regs = (len(inputs) + 7) // 8
for i in range(regs):
    net = (inputs + [V, G, V])[i * 8 : i * 8 + 8]
    p = {
        1: ("nPL", "SR_LOAD"),
        2: ("CLK", "SR_CLK"),
        7: ("nQH", "-"),
        8: ("GND", G),
        9: ("QH", "SR_DATA" if i == 0 else "SR" + str(i)),
        10: ("SER", G if i == regs - 1 else "SR" + str(i + 1)),
        15: ("INH", G),
        16: ("VCC", V),
    }
    for pin, n in zip([11, 12, 13, 14, 3, 4, 5, 6], net, strict=True):
        p[pin] = ("D" + str(pin), n)
    add("U", "SN74HC165N", A, p)
    cap("100nF X7R 25V", V, G, A)
for op, bank in banks.items():
    _, pinmap = gate_defs[op]
    ref, i = bank[-1]
    for nn in pinmap[i:]:
        for j in nn[:-1]:
            PARTS[ref]["pins"][str(j)] = ("unused_IN", G)
        PARTS[ref]["pins"][str(nn[-1])] = ("unused_OUT", "-")
