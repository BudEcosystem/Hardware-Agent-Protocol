"""Point-to-point production-intent circuit, indexed by actual package pad numbers."""

from collections import Counter
from pathlib import Path
import csv

P = Path(__file__).resolve().parent
PARTS = {}
GATES = []
cnt = Counter()
V, G, L = "READ_3V3", "HRET", "V3"
channels = (
    "J_NEAR_OPEN",
    "J_NEAR_GRIP",
    "J_FAR_OPEN",
    "J_FAR_GRIP",
    "J_BOLT",
    "J_KEY",
    "G_OPEN",
    "G_CLOSED",
    "G_BOLT",
    "G_KEY",
)
eol = (4700, 5600, 6800, 8200, 10000, 12100, 14700, 17800, 22100, 27400)


def part(kind, mpn, grp, pins, value=None):
    cnt[kind] += 1
    ref = kind + str(cnt[kind])
    PARTS[ref] = dict(
        mpn=mpn,
        group=grp,
        value=value or mpn,
        pins={str(i): (n, v) for i, (n, v) in enumerate(pins, 1)},
    )
    return ref


def res(value, a, b, grp="Controller"):
    return part(
        "R",
        str(value)
        + ("Ω 1% 0402" if grp in ("Jaw stock", "Gate stock") else "Ω 1% 0603"),
        grp,
        [("1", a), ("2", b)],
    )


def cap(a, b, grp="Controller", v="100nF 16V X7R"):
    return part("C", v, grp, [("1", a), ("2", b)])


def names(mpn, grp, net, nm):
    return part("U", mpn, grp, list(zip(nm.split(), net, strict=True)))


# Physical RP2040 Pico H pin map, including the power returns.
gpio_pin = (
    1,
    2,
    4,
    5,
    6,
    7,
    9,
    10,
    11,
    12,
    14,
    15,
    16,
    17,
    19,
    20,
    21,
    22,
    24,
    25,
    26,
    27,
    29,
)
gp = (
    [f"LED_{n}" for n in channels]
    + [f"MUX_{i}" for i in range(4)]
    + [f"CMD_{i}" for i in range(4)]
    + ["FRAME_PULSE", "FRAME_OK", "F_SDA", "F_SCL", "-"]
)
pico = [("DNC", "-")] * 40
for i, pin in enumerate(gpio_pin):
    pico[pin - 1] = (f"GP{i}", gp[i])
for pin in [3, 8, 13, 18, 23, 28, 33, 38]:
    pico[pin - 1] = ("GND", G)
for pin, n, v in [
    (31, "GP26", "ADC_RX"),
    (32, "GP27", "LED_SHUNT"),
    (36, "3V3", V),
    (39, "VSYS", "PICO_VSYS"),
]:
    pico[pin - 1] = (n, v)
part("U", "SC0917", "Controller", pico, "Pico H")
part("D", "SS14", "Controller", [("K", "PICO_VSYS"), ("A", L)])
cap("PICO_VSYS", G, v="10uF 10V X7R")
cap(V, G)
res(47, "LED_SHUNT", G)
# CD74HC4067M: left side COM,7..0,S0,S1,GND. Right side S3,S2,E,15..8,VCC.
ports = ["S_" + v for v in channels] + [f"MON_{i}" for i in range(4)] + ["MON_V3", G]
for i, n in enumerate(channels):
    loc = "Jaw stock" if i < 6 else "Gate stock"
    res(220, "LED_" + n, "E_" + n)
    res(10000, V, "S_" + n)
    res(eol[i], "S_" + n, G, loc)
    part(
        "Q",
        "VCNT2020",
        loc,
        [("E", G), ("C", "S_" + n), ("A", "E_" + n), ("K", "LED_SHUNT")],
        n,
    )
names(
    "CD74HC4067M96",
    "Controller",
    [
        "ADC_RX",
        *reversed(ports[:8]),
        "MUX_0",
        "MUX_1",
        G,
        "MUX_3",
        "MUX_2",
        G,
        *reversed(ports[8:]),
        V,
    ],
    "COM Y7 Y6 Y5 Y4 Y3 Y2 Y1 Y0 S0 S1 GND S3 S2 nE Y15 Y14 Y13 Y12 Y11 Y10 Y9 Y8 VCC",
)
cap(V, G)
names(
    "FMAMSDXX015WC2C3",
    "Jaw stock",
    [V, "-", G, "F_SCL", "F_SDA", "-"],
    "VS NC GND SCL SDA NC",
)
cap(V, G, "Jaw stock")
res(2200, V, "F_SCL")
res(2200, V, "F_SDA")


# Wiring connector order. Both separate flying harnesses are dissimilar.
def harness(partno, sel, extras):
    v = [a for n in sel for a in ("E_" + n, "S_" + n)] + ["LED_SHUNT", G] + extras
    part("J", partno, "Field looms", [(str(i), a) for i, a in enumerate(v, 1)])


harness("0430452012", channels[:6], [V, G, "F_SCL", "F_SDA", "-", "-"])
harness("0430451012", channels[6:], [])
out = ["JAW_OPEN", "JAW_GRIP", "GATE_OPEN", "GATE_CLOSED"]
cmd = ["CMD_" + str(i) for i in range(4)]
drv = ["DRV_" + str(i) for i in range(4)]
names(
    "SN74LVC125APWR",
    "Monitoring",
    [G, cmd[0], drv[0], G, cmd[1], drv[1], G, drv[2], cmd[2], G, drv[3], cmd[3], G, L],
    "OE1 1A 1Y OE2 2A 2Y GND 3Y 3A OE3 4Y 4A OE4 VCC",
)
cap(L, G, "Monitoring")
for i in range(4):
    res(330, drv[i], out[i], "Monitoring")
    res(47000, cmd[i], G, "Monitoring")
# HC85 compares at the receiving carrier plug, after the series resistors.
names(
    "CD74HC85M96",
    "Monitoring",
    [
        out[3],
        G,
        L,
        G,
        "-",
        "EQUAL",
        "-",
        G,
        out[0],
        drv[0],
        out[1],
        drv[1],
        drv[2],
        out[2],
        drv[3],
        L,
    ],
    "B3 IL IE IG OG OE OL GND B0 A0 B1 A1 A2 B2 A3 VCC",
)
cap(L, G, "Monitoring")
names(
    "SN74LVC1G123DCTR",
    "Monitoring",
    [G, "FRAME_PULSE", "FRAME_OK", G, "RECENT", "TIME_C", "TIME_R", L],
    "nA B nCLR GND Q Cext RextCext VCC",
)
cap(L, G, "Monitoring")
res(150000, L, "TIME_R", "Monitoring")
cap("TIME_R", "TIME_C", "Monitoring", "100nF 5% C0G or film")
res(47000, "FRAME_OK", G, "Monitoring")
res(47000, "FRAME_PULSE", G, "Monitoring")
names(
    "SN74LVC1G11DBVR",
    "Monitoring",
    ["RACK_SWITCH", G, "EQUAL", "RACK", L, "RECENT"],
    "A GND B Y VCC C",
)
cap(L, G, "Monitoring")
res(10000, "RACK_SWITCH", G, "Monitoring")
loader = list(csv.DictReader((P.parent / "electronics/connections.csv").open()))
for nm in ("J4", "J5", "J6"):
    a = [(r["Pin function"], r["Net"]) for r in loader if r["Reference"] == nm]
    part("J", "XHP-10 to loader " + nm, "Field looms", a)
    field = [
        (n, "RACK_SWITCH" if v == "RACK" else ("-" if v in out else v)) for n, v in a
    ]
    part("J", "B10B-XH-A(LF)(SN) field " + nm, "Field looms", field)

for i, n in enumerate([*out, L]):
    monitor = f"MON_{i}" if i < 4 else "MON_V3"
    res(10000, n, monitor, "Monitoring")
    res(10000, monitor, G, "Monitoring")
