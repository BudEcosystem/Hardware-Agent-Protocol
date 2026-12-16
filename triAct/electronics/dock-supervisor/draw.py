"""Emit the editable KiCad first-article wiring schematic and exact point-to-point schedule."""

import csv
import uuid
import sys
from collections import Counter
from pathlib import Path

from circuit import PARTS, P, GATES

sys.path.insert(0, str(P.parents[2] / "hardware/actuator/pcb"))
from sexpr import dumps, Q


def q(s):
    return Q(str(s))


def uid(k):
    return str(
        uuid.uuid5(uuid.NAMESPACE_URL, "https://triact.invalid/dock-supervisor/v1/" + k)
    )


def write(p, s):
    p.write_text(dumps(s) + "\n")


def effects(size=0.85, hide=False):
    return [
        "effects",
        ["font", ["size", size, size]],
        *([["hide", "yes"]] if hide else []),
    ]


def prop(n, v, x, y, hide=False):
    return ["property", q(n), q(v), ["at", x, y, 0], effects(0.84, hide)]


def stroke(w=0.2):
    return ["stroke", ["width", w], ["type", "default"]]


def pos(x):
    return round(x, 4)


def pin_type(ref, n):
    if ref.startswith("U"):
        if n in ("IN", "SENSE", "nMR", "WDI", "SET1", "EN") or n.startswith(
            ("IN", "1nCLR", "1CLK", "1nPRE", "1D", "2nCLR", "2CLK", "2nPRE", "2D")
        ):
            return "input"
        if n in ("nRESET", "nWDO", "ENOUT", "OUTA", "OUTB"):
            return "open_collector"
        if n == "OUT" or n.startswith(("Y", "1Q", "1nQ", "2Q", "2nQ")):
            return "output"
    return "passive"


name = "dock-supervisor"
lib = "DockSupervisor"
root = uid("root")
syms = []
sheet = [
    "kicad_sch",
    ["version", 20250114],
    ["generator", q("eeschema")],
    ["uuid", q(root)],
    ["paper", q("User"), 1320, 1080],
    [
        "title_block",
        [
            "title",
            q(
                "Stage dock supervisor | isolated proof channels, hold and motor contacts"
            ),
        ],
        ["rev", q("A — first-article wiring")],
        [
            "comment",
            1,
            q(
                "All nets are literal physical conductors. External contacts shown de-energized."
            ),
        ],
    ],
]


def txt(s, x, y, size=1.4):
    sheet.append(
        [
            "text",
            q(s),
            ["exclude_from_sim", "no"],
            ["at", x, y, 0],
            ["effects", ["font", ["size", size, size]], ["justify", "left"]],
            ["uuid", q(uid(s + str(x) + str(y)))],
        ]
    )


def draw(ref, d, x, y):
    pins = sorted(d["pins"], key=lambda n: int(n))
    n = (len(pins) + 1) // 2
    h = 1.27 * n + 1.27
    w = 8.89 if len(pins) > 2 else 3.81
    xy = {
        pn: ((-1 if i < n else 1) * (w + 2.54), pos(1.27 * (n - 1) - 2.54 * (i % n)))
        for i, pn in enumerate(pins)
    }
    libref = ref
    art = [
        "rectangle",
        ["start", -w, h],
        ["end", w, -h],
        stroke(),
        ["fill", ["type", "background"]],
    ]
    sym = [
        "symbol",
        q(libref),
        ["pin_names", ["offset", 0.45]],
        ["exclude_from_sim", "no"],
        ["in_bom", "yes"],
        ["on_board", "no"],
        prop("Reference", ref.rstrip("0123456789"), 0, h + 3),
        prop("Value", d["value"], 0, h + 1.5),
        ["symbol", q(libref + "_0_1"), art],
    ]
    unit = ["symbol", q(libref + "_1_1")]
    for pn, (dx, dy) in xy.items():
        nm, net = d["pins"][pn]
        unit.append(
            [
                "pin",
                pin_type(ref, nm),
                "line",
                ["at", dx, dy, 0 if dx < 0 else 180],
                ["length", 2.54],
                ["name", q(nm), effects(0.70)],
                ["number", q(pn), effects(0.8)],
            ]
        )
    sym.append(unit)
    syms.append(sym)
    xx = pos(round(x / 1.27) * 1.27)
    yy = pos(round(y / 1.27) * 1.27)
    item = [
        "symbol",
        ["lib_id", q(lib + ":" + libref)],
        ["at", xx, yy, 0],
        ["unit", 1],
        ["exclude_from_sim", "no"],
        ["in_bom", "yes"],
        ["on_board", "no"],
        ["dnp", "no"],
        ["uuid", q(uid(ref))],
        prop("Reference", ref, xx, pos(yy - h - 3.1)),
        prop("Value", d["value"], xx, pos(yy - h - 1.6)),
    ]
    for pn, (dx, dy) in xy.items():
        nm, net = d["pins"][pn]
        prefix = ref + "/" + pn
        item.append(["pin", q(pn), ["uuid", q(uid("pin/" + prefix))]])
        px, py = pos(xx + dx), pos(yy - dy)
        if net == "-":
            sheet.append(
                ["no_connect", ["at", px, py], ["uuid", q(uid("nc/" + prefix))]]
            )
            continue
        ex = pos(px + (8.89 if dx > 0 else -8.89))
        sheet.append(
            [
                "wire",
                ["pts", ["xy", px, py], ["xy", ex, py]],
                stroke(0),
                ["uuid", q(uid("wire/" + prefix))],
            ]
        )
        sheet.append(
            [
                "label",
                q(net),
                ["at", ex, py, 0],
                [
                    "effects",
                    ["font", ["size", 0.82, 0.82]],
                    ["justify", "left", "bottom"],
                ],
                ["uuid", q(uid("label/" + prefix))],
            ]
        )
    item.append(
        [
            "instances",
            [
                "project",
                q(name),
                ["path", q("/" + root), ["reference", q(ref)], ["unit", 1]],
            ],
        ]
    )
    sheet.append(item)


def table(p, header, rows):
    with p.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


layout = [
    ("Controller", 5, 5, 420, 275),
    ("Hard gating", 430, 5, 550, 275),
    ("Loader witnesses", 985, 5, 325, 275),
    ("Dock reader", 5, 285, 390, 430),
    ("Isolated outputs", 400, 285, 480, 430),
    ("Rail X_OFF", 885, 285, 210, 210),
    ("Rail Y_OFF", 1100, 285, 210, 210),
    ("Rail EXT_OFF", 885, 500, 210, 215),
    ("Rail CND_OFF", 1100, 500, 210, 215),
    ("Mirror XA", 5, 720, 320, 355),
    ("Mirror XB", 330, 720, 320, 355),
    ("Mirror EA", 655, 720, 320, 355),
    ("Mirror EB", 980, 720, 330, 355),
]
for gr, x, y, w, h in layout:
    txt(gr, x + 4, y + 3, 2.4)
    border = [
        "rectangle",
        ["start", x, y + 6],
        ["end", x + w, y + h],
        stroke(0.15),
        ["fill", ["type", "none"]],
        ["uuid", q(uid(gr))],
    ]
    sheet.append(border)
    rs = [r for r, d in PARTS.items() if d["group"] == gr]
    rs.sort(
        key=lambda r: (
            -len(PARTS[r]["pins"]),
            r.rstrip("0123456789"),
            int(r.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")),
        )
    )
    nc = max(1, int(w // 63))
    heights = [0] * nc
    for r in rs:
        d = PARTS[r]
        col = min(range(nc), key=heights.__getitem__)
        n = (len(d["pins"]) + 1) // 2
        top = y + 12 + heights[col]
        off = 1.27 * n + 6.5
        draw(r, d, x + (col + 0.5) * w / nc, top + off)
        heights[col] += 2 * off + 1.0
    assert max(heights) < h - 9, (gr, max(heights))
from copy import deepcopy

embedded = deepcopy(syms)
for s, r in zip(embedded, [str(v[1]) for v in syms]):
    # Q is a string subclass that carries quoting only on serialization.
    s[1] = q(lib + ":" + r)
sheet.insert(6, ["lib_symbols", *embedded])
sheet.append(["embedded_fonts", "no"])
write(P / (name + ".kicad_sch"), sheet)
write(
    P / "DockSupervisor.kicad_sym",
    [
        "kicad_symbol_lib",
        ["version", 20231120],
        ["generator", q("kicad_symbol_editor")],
        *syms,
    ],
)
write(
    P / "sym-lib-table",
    [
        "sym_lib_table",
        ["version", 7],
        [
            "lib",
            ["name", q(lib)],
            ["type", q("KiCad")],
            ["uri", q("${KIPRJMOD}/DockSupervisor.kicad_sym")],
            ["options", q("")],
            ["descr", q("First-article discrete wiring parts")],
        ],
    ],
)
table(
    P / "connections.csv",
    ["Reference", "Part", "Pin", "Function", "Net"],
    (
        [r, d["mpn"], n, pn, net]
        for r, d in PARTS.items()
        for n, (pn, net) in d["pins"].items()
    ),
)
table(P / "logic.csv", ["package", "gate", "output", "input1", "input2"], GATES)
counts = Counter(d["mpn"] for d in PARTS.values())
table(
    P / "parts.csv",
    ["part or selection", "quantity", "references"],
    [
        (k, v, " ".join(r for r, d in PARTS.items() if d["mpn"] == k))
        for k, v in counts.items()
    ],
)
print(len(PARTS), "parts", len(GATES), "gates")
