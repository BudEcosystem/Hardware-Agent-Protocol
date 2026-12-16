"""Physical pin and wire definitions for the dock power interposer. All voltages are SELV."""

from collections import defaultdict
from pathlib import Path

P = Path(__file__).resolve().parent
PARTS = {}
GATES = []
banks = defaultdict(list)
counter = defaultdict(int)
GND, V, P12 = "CTRL_0V", "CTRL_3V3", "COIL12"


def part(ref, mpn, group, pins, title=None):
    assert ref not in PARTS
    PARTS[ref] = dict(
        mpn=mpn,
        group=group,
        value=title or mpn,
        pins={
            str(k): (v if isinstance(v, tuple) else (str(k), v))
            for k, v in pins.items()
        },
    )


def passive(prefix, value, a, b, group="Conditioning"):
    counter[prefix] += 1
    ref = f"{prefix}{counter[prefix]}"
    part(ref, value, group, {1: a, 2: b})
    return ref


def R(value, a, b, g="Conditioning"):
    return passive("R", value, a, b, g)


def C(value, a, b, g="Conditioning"):
    return passive("C", value, a, b, g)


def diode(mpn, anode, cathode, g="Conditioning"):
    ref = passive("D", mpn, cathode, anode, g)
    PARTS[ref]["pins"] = {"1": ("K", cathode), "2": ("A", anode)}
    return ref


def con(ref, name, nets, group):
    part(ref, name, group, {i: n for i, n in enumerate(nets, 1)})


# New source. Independent regulated 12 V. Nothing taps the approved carrier PCB.
con("J1", "Regulated SELV 12 V 1 A", ["SRC12", GND], "Supply")
part("F1", "Littelfuse 0218.315MXP T315mA", "Supply", {1: "SRC12", 2: P12})
part("U1", "TSR 1-2433", "Supply", {1: ("IN", P12), 2: ("GND", GND), 3: ("OUT", V)})
C("10uF/25V", P12, GND, "Supply")
C("10uF/10V", V, GND, "Supply")
part(
    "U2",
    "TPS3808G01DBVR",
    "Supply",
    {
        1: ("nRESET", "PG"),
        2: ("GND", GND),
        3: ("nMR", V),
        4: ("CT", "-"),
        5: ("SENSE", "VIN_DIV"),
        6: ("VDD", V),
    },
)
R("249k 1%", P12, "VIN_DIV", "Supply")
R("10k 1%", "VIN_DIV", GND, "Supply")
part(
    "U3",
    "TPS3808G33DBVR",
    "Supply",
    {
        1: ("nRESET", "PG"),
        2: ("GND", GND),
        3: ("nMR", V),
        4: ("CT", "-"),
        5: ("SENSE", V),
        6: ("VDD", V),
    },
)
R("10k", V, "PG", "Supply")
part(
    "U4",
    "TPS3431SDRBR",
    "Host watchdog",
    {
        1: ("VDD", V),
        2: ("CWD", "WD_RANGE"),
        3: ("EN", V),
        4: ("GND", GND),
        5: ("SET1", V),
        6: ("WDI", "HB"),
        7: ("nWDO", "WD_OK"),
        8: ("ENOUT", "-"),
        9: ("PAD", GND),
    },
)
R("10k 1%", V, "WD_RANGE", "Host watchdog")
R("10k", V, "WD_OK", "Host watchdog")
con(
    "J2",
    "FTDI TTL-232R-3V3 (plain 0.1 inch)",
    [GND, "-", "-", "-", "-", "RTS_N"],
    "Host watchdog",
)
R("1k", "RTS_N", "RTS_IN", "Host watchdog")
R("100k", "RTS_IN", GND, "Host watchdog")
con("J3", "Momentary N/O physical ARM", [P12, "ARM_RAW"], "Host watchdog")

labels = ("XA", "XB", "EA", "EB")
con(
    "J4",
    "Dock four NO commands (eight poles)",
    [n for ch in labels for n in (P12, "REQ_" + ch)] + ["PILOT_CMD", GND],
    "Dock interface",
)
con(
    "J5",
    "Four individual isolated NC feedbacks",
    [n for ch in labels for n in ("FB_" + ch + "1", "FB_" + ch + "2")]
    + ["PILOT_FB", GND],
    "Dock interface",
)

for axis, i in (("X", 6), ("Y", 8)):
    # New pigtails mate to the existing axis tile and carrier. Nonmotor conductors straight through.
    domain = ["LOG", "RTN", "P", "N"]
    for offset, side in enumerate(("SOURCE", "LOAD")):
        con(
            "J" + str(i + offset),
            "PHR-5 harness to " + ("tile J2" if offset == 0 else "carrier J13/J14"),
            [axis + "_" + n for n in domain] + [axis + "_" + side],
            "Field contacts",
        )
for i, side in ((10, "SOURCE"), (11, "LOAD")):
    con(
        "J" + str(i),
        "VHR-6N to hub J24" if i == 10 else "Binder 09 0124 00 06",
        ["EXT_HK", "EXT_HRET", "EXT_P", "EXT_N", "E_" + side, "E_RTN"],
        "Field contacts",
    )

# Dry NC terminal 11/12 is reserved only for the external supervisor. NC 21/22
# and proof NO 63/64 are separately wetted and observed by the local interlock.
for k, ch in enumerate(labels, 1):
    xy = k <= 2
    m = "X" if xy else "E"
    pins = {
        0: ("COIL-", "COL_" + ch),
        1: ("COIL+", "REQ_" + ch),
        11: ("NC", "FB_" + ch + "1"),
        12: ("NC", "FB_" + ch + "2"),
        21: ("NC", P12),
        22: ("NC", "OFF_RAW_" + ch),
        63: ("NO", P12),
        64: ("NO", "ON_RAW_" + ch),
        43: ("NO", m + ("_SOURCE" if k % 2 else "_MID")),
        44: ("NO", m + ("_MID" if k % 2 else "_LOAD")),
    }
    if xy:
        pins[53] = ("NO", "Y_SOURCE" if k == 1 else "Y_MID")
        pins[54] = ("NO", "Y_MID" if k == 1 else "Y_LOAD")
    else:
        pins[53] = ("NO", "-")
        pins[54] = ("NO", "-")
    discharge = ("X", "Y", "E", "E")[k - 1]
    pins[31] = ("NC", discharge + "_LOAD")
    pins[32] = ("NC", discharge + "_BLEED")
    part("K" + str(k), "G7SA-3A3B DC12 / P7SA-14F", "Field contacts", pins)
    part(
        "Q" + str(k),
        "BC33740TA",
        "Coil drive",
        {1: ("C", "COL_" + ch), 2: ("B", "BASE_" + ch), 3: ("E", GND)},
    )
    R("470R 1%", m + "_ENABLE", "BASE_" + ch, "Coil drive")
    R("47k", "BASE_" + ch, GND, "Coil drive")
    # Bidirectional across coil. No reverse clamp through an arbitrary other rail.
    passive("D", "SMBJ15CA", "REQ_" + ch, "COL_" + ch, "Coil drive")

for a, rs, rn in (
    ("X", "680R 1W", "22R 10W"),
    ("Y", "680R 1W", "22R 10W"),
    ("E", "680R 1W", "47R 5W"),
):
    R(rs, a + "_LOAD", a + "_RTN", "Field contacts")
    R(rn, a + "_BLEED", a + "_RTN", "Field contacts")

# Remote 2.2k end-of-line resistors are beyond both detachable connectors.
# The command EOL is additionally series-gated by the dock supervisor HEALTH dry relay.
R("10k 1%", P12, "PILOT_HI", "Dock interface")
R("10k 1%", "PILOT_HI", "PILOT_LO", "Dock interface")
R("10k 1%", "PILOT_LO", GND, "Dock interface")
for index, signal in enumerate(("CMD", "FB")):
    raw = "PILOT_" + signal
    valid = raw + "_OK"
    R("2.2k 1%", P12, raw, "Dock interface")
    R("10k", V, valid, "Dock interface")
    part(
        "U" + str(40 + index),
        "TLV1702ID",
        "Dock interface",
        {
            1: ("OUTA", valid),
            2: ("INA-", "PILOT_LO"),
            3: ("INA+", raw),
            4: ("GND", GND),
            5: ("INB+", "PILOT_HI"),
            6: ("INB-", raw),
            7: ("OUTB", valid),
            8: ("VCC", P12),
        },
    )
NEXT_IC = 8
# Implement actual packages; feedback is through physical output and input pins.
QUAD = ((1, 2, 3), (4, 5, 6), (9, 10, 8), (12, 13, 11))
HEX = ((1, 2), (3, 4), (5, 6), (9, 8), (11, 10), (13, 12))


def gate(kind, out, *ins):
    global NEXT_IC
    for existing in GATES:
        if existing[2] == out:
            assert existing[1:] == (kind, out, *ins)
            return out
    pkg = {
        "AND": "SN74HC08N",
        "OR": "SN74HC32N",
        "NAND": "SN74HC00N",
        "INV": "SN74HC14N",
    }[kind]
    pinmap = HEX if kind == "INV" else QUAD
    if not banks[pkg] or banks[pkg][-1][1] == len(pinmap):
        ref = "U" + str(NEXT_IC)
        NEXT_IC += 1
        part(ref, pkg, "Hard logic", {7: ("GND", GND), 14: ("VCC", V)})
        banks[pkg].append([ref, 0])
    ref, idx = banks[pkg][-1]
    pn = pinmap[idx]
    banks[pkg][-1][1] += 1
    for p, n in zip(pn, (*ins, out), strict=True):
        PARTS[ref]["pins"][str(p)] = (("Y" if p == pn[-1] else "IN") + str(idx + 1), n)
    GATES.append((ref, kind, out, *ins))
    return out


def all_(out, *ins):
    v = ins[0]
    for i, n in enumerate(ins[1:], 1):
        v = gate("AND", out if i == len(ins) - 1 else out + "_and" + str(i), v, n)
    return v


def any_(out, *ins):
    v = ins[0]
    for i, n in enumerate(ins[1:], 1):
        v = gate("OR", out if i == len(ins) - 1 else out + "_or" + str(i), v, n)
    return v


def inv(n, out=None):
    return gate("INV", out or "N_" + n, n)


def schmitt(n, out):
    return inv(inv(n), out)


def input12(raw, out):
    R("36k 1%", raw, raw + "_DIV")
    R("12k 1%", raw + "_DIV", GND)
    R("2.7k 0.25W", raw, GND)
    return schmitt(raw + "_DIV", out)


for ch in labels:
    for pre in ("REQ_", "ON_RAW_", "OFF_RAW_"):
        input12(pre + ch, pre.split("_")[0] + ch)
input12("ARM_RAW", "ARM_LOGIC")


def delayed_on(inp, out, res, cap):
    rc = out + "_RC"
    R(res, inp, rc)
    C(cap, rc, GND)
    # Rapid cancellation via separate 1k in series with the clamp diode.
    R("1k", rc, rc + "_D")
    diode("1N4148", rc + "_D", inp)
    return schmitt(rc, out)


delayed_on("ARM_LOGIC", "ARM_EDGE", "100k", "0.1uF film")
schmitt("RTS_IN", "HB")
inv("HB", "HB_FALL")
all_("WD_READY", "PG", "WD_OK", "PILOT_CMD_OK", "PILOT_FB_OK")
# Unit pin table TI SN74HC74N DIP. Clock1 remembers a genuine host falling edge;
# clock2 is a local physical button only. Both clears are asynchronous.
part(
    "U5",
    "SN74HC74N",
    "Host watchdog",
    {
        1: ("1nCLR", "WD_READY"),
        2: ("1D", V),
        3: ("1CLK", "HB_FALL"),
        4: ("1nPRE", V),
        5: ("1Q", "HB_FIRST"),
        6: ("1nQ", "-"),
        7: ("GND", GND),
        8: ("2nQ", "-"),
        9: ("2Q", "ARMED"),
        10: ("2nPRE", V),
        11: ("2CLK", "ARM_EDGE"),
        12: ("2D", "ARM_SAFE_D"),
        13: ("2nCLR", "CAN_ARM"),
        14: ("VCC", V),
    },
)
part(
    "U6",
    "SN74HC74N",
    "Host watchdog",
    {
        1: ("1nCLR", "WD_READY"),
        2: ("1D", "HB_FIRST"),
        3: ("1CLK", "HB_FALL"),
        4: ("1nPRE", V),
        5: ("1Q", "HOST_SEEN"),
        6: ("1nQ", "-"),
        7: ("GND", GND),
        8: ("2nQ", "-"),
        9: ("2Q", "-"),
        10: ("2nPRE", V),
        11: ("2CLK", GND),
        12: ("2D", GND),
        13: ("2nCLR", GND),
        14: ("VCC", V),
    },
)
for mode, two in (("X", labels[:2]), ("E", labels[2:])):
    all_(mode + "_REQ", *["REQ" + k for k in two])
    any_(mode + "_ANY", *["REQ" + k for k in two])
    inv(mode + "_ANY", mode + "_NONE")
    all_(mode + "_OFF", *["OFF" + k for k in two])
    all_(mode + "_ON", *["ON" + k for k in two])
all_("CONFLICT", "X_ANY", "E_ANY")
inv("CONFLICT", "REQUEST_VALID")
all_("NEUTRAL", "X_NONE", "E_NONE", "X_OFF", "E_OFF", inv("X_ON"), inv("E_ON"))
delayed_on("NEUTRAL", "NEUTRAL_STABLE", "150k 1%", "1uF film 5%")
all_("ARM_SAFE_D", "NEUTRAL_STABLE", "NEUTRAL")
all_("CAN_ARM", "WD_READY", "HOST_SEEN", "REQUEST_VALID", inv("OUTPUT_FAULT"))


def latch(out, setn, clearn):
    # The mutually exclusive set and reset equations implement an active-low NAND latch.
    gate("NAND", out, setn, out + "_BAR")
    gate("NAND", out + "_BAR", clearn, out)


all_("TOKEN_SET", "NEUTRAL_STABLE", "ARMED", "NEUTRAL")
any_("TOKEN_CLEAR", "X_MODE", "E_MODE", inv("ARMED"), "CONFLICT")
latch("TOKEN", inv("TOKEN_SET"), inv("TOKEN_CLEAR"))
for a, op in (("X", "E"), ("E", "X")):
    all_(
        a + "_VALID",
        "ARMED",
        a + "_REQ",
        op + "_NONE",
        op + "_OFF",
        inv(op + "_ON"),
        "CAN_ARM",
    )
    all_(a + "_START", "TOKEN", a + "_VALID", a + "_OFF", inv(a + "_ON"))
    latch(a + "_MODE", inv(a + "_START"), a + "_VALID")
    all_(a + "_ENABLE", a + "_MODE", a + "_VALID")
    # Observe both guided auxiliary sets after a bounded pickup or dropout interval.
    for ch in labels[:2] if a == "X" else labels[2:]:
        all_(
            "BADON_" + ch,
            a + "_ENABLE",
            any_("NOTMADE_" + ch, inv("ON" + ch), "OFF" + ch),
        )
        all_(
            "BADOFF_" + ch,
            inv(a + "_ENABLE"),
            any_("NOTOPEN_" + ch, inv("OFF" + ch), "ON" + ch),
        )
any_("OUTPUT_DISAGREE", *["BAD" + s + "_" + ch for ch in labels for s in ("ON", "OFF")])
delayed_on("OUTPUT_DISAGREE", "OUTPUT_FAULT", "150k 1%", "1uF film 5%")
# Park unused CMOS inputs. Outputs deliberately unused are recorded, never tied.
for pkg, packages in banks.items():
    topology = HEX if pkg == "SN74HC14N" else QUAD
    for ref, used in packages:
        for idx, pn in enumerate(topology[used:], used + 1):
            for p in pn:
                PARTS[ref]["pins"][str(p)] = (
                    "UNUSED" + str(idx),
                    "-" if p == pn[-1] else GND,
                )
for ref in list(PARTS):
    if ref.startswith("U"):
        C("100nF X7R", P12 if ref in ("U40", "U41") else V, GND, "Local bypass")
