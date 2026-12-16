"""Replay coil controls against real exported KiCad pin nets and SPICE the private output rails."""

import argparse, csv, hashlib, json, math, os, re, shutil, subprocess, tempfile
from collections import defaultdict
from itertools import product
from pathlib import Path
from xml.etree import ElementTree as ET
from circuit import P, PARTS, labels, HEX, QUAD

REVIEW = P / "review"
ROOT = P.parent.parent


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def xml(path):
    x = ET.parse(path).getroot()
    parts = {c.get("ref"): c.findtext("value") for c in x.find("components")}
    pins = {r: {} for r in parts}
    for n in x.find("nets"):
        for p in n.findall("node"):
            pins[p.get("ref")][p.get("pin")] = n.get("name").removeprefix("/")
    return parts, pins


def same(w, *refs):
    nets = {w[r][str(p)] for (r, p) in refs}
    assert len(nets) == 1, (refs, nets)
    return nets.pop()


def hardware(kicad):
    paths = {
        "hub": ROOT / "electronics/hub-controller",
        "tile": ROOT / "electronics/axis-power",
        "rear": ROOT / "electronics/hub-interface",
        "loader": ROOT / "loader/electronics",
        "split": ROOT / "electronics/axis-power-loader",
    }
    result = {}
    with tempfile.TemporaryDirectory() as d:
        for key, folder in paths.items():
            (source,) = folder.glob("*.kicad_sch")
            out = Path(d) / (key + ".xml")
            subprocess.run(
                [
                    *kicad,
                    "sch",
                    "export",
                    "netlist",
                    "--format",
                    "kicadxml",
                    "-o",
                    str(out),
                    str(source),
                ],
                check=True,
            )
            _, w = xml(out)
            result[key] = {
                "source": str(source.relative_to(ROOT)),
                "sha256": sha(source),
            }
            if key == "hub":
                for ix in (3, 4):
                    for pin in range(1, 6):
                        assert same(
                            w, (f"J{10 + ix}", pin), ("J20", 5 * (ix - 1) + pin)
                        ).startswith(f"AX0{ix}_")
                    assert w["J" + str(ix)]["7"] == f"AX0{ix}_PERMIT"
                assert same(w, ("J24", 5), ("K1", 1)) == "L_MOTION"
                assert same(w, ("K1", 3), ("U20", 16)) == "L_PROT"
                assert same(w, ("U19", 16), ("J24", 1)) == "L_CTRL"
                assert w["J24"]["2"] == "H_GND" and w["J24"]["6"] == "L_GND"
                assert same(w, ("U18", 2), ("U7", 8)) == "LOADER_GO"
            elif key == "tile":
                assert same(w, ("U7", 16), ("K1", 10)) == "VM_FUSE"
                assert same(w, ("J2", 5), ("K1", 5), ("K1", 6)) == "VM_SW"
                assert same(w, ("J1", 7), ("U4", 2), ("U5", 2)) == "HARD_PERMIT"
                assert same(w, ("U6", 16), ("J2", 1)) == "LOG12"
            elif key == "rear":
                names = [r for r in w if r.startswith("J") and len(w[r]) >= 44]
                assert len(names) == 2, names
                for i in range(1, 45):
                    same(w, (names[0], i), (names[1], i))
            elif key == "loader":
                assert (
                    same(w, ("J1", 5), ("J2", 1), ("U14", 16), ("U15", 16), ("U16", 16))
                    == "MOT12"
                )
                assert w["J6"]["10"] == "STAGE_SAFE"
            else:
                assert (
                    w["J1"]["1"] == "MOT12"
                    and w["J3"]["1"] == "HK12"
                    and w["J3"]["2"] == "HRET"
                )
                assert (
                    same(w, ("J2", 1), ("U6", 16)) == "LOG12"
                    and w["J2"]["5"] == "VM_SW"
                )
    return result


class Logic:
    """Discrete 1-ms bench model. CMOS functions and interconnect come from Eeschema XML."""

    def __init__(self):
        self.parts, self.w = xml(REVIEW / "wiring.xml")
        self.v = defaultdict(bool)
        self.v["CTRL_3V3"] = True
        self.gates = []
        for ref, value in self.parts.items():
            if ref.startswith("U") and value in (
                "SN74HC14N",
                "SN74HC08N",
                "SN74HC32N",
                "SN74HC00N",
            ):
                for pn in HEX if value == "SN74HC14N" else QUAD:
                    ids = [self.w[ref].get(str(p)) for p in pn]
                    if ids[-1] and not ids[-1].startswith("unconnected-"):
                        self.gates.append((value, ids[-1], ids[:-1]))
        self.known = [False] * 4
        self.weld = [False] * 4
        self.leads = [True] * 4
        self.stuck = [False] * 4
        self.pilots = [True, True]
        self.cmd = [False] * 4
        self.power = True
        self.arm = False
        self.beating = True
        self.host = False
        self.t = 0
        self.edge = 0
        self.ready_at = 20
        self.wd_reset_end = 0
        self.delays = defaultdict(int)
        self.clocks = [None] * 3
        self.elapsed = [0] * 4
        self.states = []
        self.run(240)

    def solve(self):
        for _ in range(80):
            changed = False
            for f, out, ins in self.gates:
                vals = [self.v[n] for n in ins]
                pin = {
                    "SN74HC14N": lambda: not vals[0],
                    "SN74HC08N": lambda: all(vals),
                    "SN74HC32N": lambda: any(vals),
                    "SN74HC00N": lambda: not all(vals),
                }[f]()
                if self.v[out] != pin:
                    self.v[out] = pin
                    changed = True
            if not changed:
                return
        raise AssertionError("digital netlist did not settle")

    def step(self):
        self.t += 1
        v = self.v
        # Externally timed 20 Hz host edges, not a waveform generated in the sidecar.
        if self.beating and self.t % 25 == 0:
            self.host = not self.host
            if not self.host and self.t >= self.wd_reset_end:
                self.edge = self.t
        if self.t >= self.wd_reset_end and self.t - self.edge > 230:
            self.wd_reset_end = self.t + 200
            self.edge = self.wd_reset_end
        v["RTS_IN"] = self.host
        v["PG"] = self.power and self.t >= self.ready_at
        v["PILOT_CMD_OK"], v["PILOT_FB_OK"] = self.pilots
        v["WD_OK"] = self.t >= self.wd_reset_end
        v["ARM_RAW_DIV"] = self.arm
        for i, ch in enumerate(labels):
            v["REQ_" + ch + "_DIV"] = self.cmd[i]
            v["OFF_RAW_" + ch + "_DIV"] = not self.known[i]
            v["ON_RAW_" + ch + "_DIV"] = self.known[i] and not self.weld[i]
        delay_paths = [
            ("ARM_LOGIC", "ARM_EDGE", 10),
            ("NEUTRAL", "NEUTRAL_STABLE", 100),
            ("OUTPUT_DISAGREE", "OUTPUT_FAULT", 100),
        ]
        for src, target, ms in delay_paths:
            self.delays[target] = min(ms, self.delays[target] + 1) if v[src] else 0
            v[target + "_RC"] = self.delays[target] >= ms
        self.solve()
        ff = [("U5", (1, 2, 3, 5)), ("U6", (1, 2, 3, 5)), ("U5", (13, 12, 11, 9))]
        changes = {}
        for i, (r, (clear, data, clk, q)) in enumerate(ff):
            n = lambda pin: self.w[r][str(pin)]
            if not v[n(clear)]:
                changes[n(q)] = False
            elif self.clocks[i] is False and v[n(clk)]:
                changes[n(q)] = v[n(data)]
            self.clocks[i] = v[n(clk)]
        v.update(changes)
        self.solve()
        for i, ch in enumerate(labels):
            k = "K" + str(i + 1)
            qr = "Q" + str(i + 1)
            base = self.w[qr]["2"]
            (drive_res,) = [
                r
                for r in self.w
                if r.startswith("R")
                and self.w[r].get("2") == base
                and self.parts[r].startswith("470R")
            ]
            assert self.w[k]["0"] == self.w[qr]["1"] and self.w[k]["1"] == "REQ_" + ch
            on = (
                self.power
                and self.cmd[i]
                and self.leads[i]
                and (v[self.w[drive_res]["1"]] or self.stuck[i])
            )
            desired = on or self.weld[i]
            self.elapsed[i] = self.elapsed[i] + 1 if desired != self.known[i] else 0
            if self.elapsed[i] >= 8:
                self.known[i] = desired
        self.states.append((self.t, *self.outputs()))
        assert not (any(self.outputs()[:2]) and self.outputs()[2]), (
            "simultaneous X/Y and EXT power"
        )

    def outputs(self):
        # A weld bridges a main that is supposed to interrupt; retain upstream power in these tests.
        return (
            self.known[0] and self.known[1],
            self.known[0] and self.known[1],
            self.known[2] and self.known[3],
        )

    def run(self, ms):
        for _ in range(ms):
            self.step()

    def set(self, pat):
        self.cmd = [bool(int(v)) for v in pat]

    def press(self):
        self.arm = True
        self.run(20)
        self.arm = False
        self.run(5)

    def check(self, expected):
        assert self.outputs() == tuple(expected), (self.t, self.outputs(), expected)

    def armed(self):
        return self.v["ARMED"]


def logic_tests():
    cases = []
    for mask in product("01", repeat=4):
        b = Logic()
        b.press()
        assert b.armed()
        b.set(mask)
        b.run(25)
        code = "".join(mask)
        b.check([code == "1100", code == "1100", code == "0011"])
        cases.append("command-" + code)
    b = Logic()
    b.press()
    for code, on in [
        ("1100", (1, 1, 0)),
        ("0000", (0, 0, 0)),
        ("0011", (0, 0, 1)),
        ("0000", (0, 0, 0)),
        ("1100", (1, 1, 0)),
    ]:
        b.set(code)
        b.run(150)
        b.check(on)
        assert b.armed()
    cases.append("autonomous-neutral-cycle-one-physical-arm")
    b.set("0011")
    b.run(250)
    b.check((0, 0, 0))
    b.set("0000")
    b.run(180)
    b.set("0011")
    b.run(40)
    b.check((0, 0, 1))
    cases.append("direct-reversal-blocked")
    # All three outcomes must stay blocked after a hand reset with selected hardware.
    for i in range(4):
        b = Logic()
        b.press()
        code = "1100" if i < 2 else "0011"
        b.set(code)
        b.run(25)
        b.weld[i] = True
        b.set("0000")
        b.run(220)
        b.check((0, 0, 0))
        assert not b.armed()
        b.press()
        assert not b.armed()
        b.set("0011" if i < 2 else "1100")
        b.run(80)
        b.check((0, 0, 0))
        cases.append("welded-main-" + labels[i])
        b = Logic()
        b.press()
        b.set(code)
        b.leads[i] = False
        b.run(200)
        b.check((0, 0, 0))
        assert not b.armed()
        b.leads[i] = True
        b.run(140)
        b.check((0, 0, 0))
        cases.append("unplugged-coil-" + labels[i])
        b = Logic()
        b.press()
        b.stuck[i] = True
        b.set(code)
        b.run(30)
        b.set("0000")
        b.run(150)
        b.check((0, 0, 0))
        cases.append("short-collector-" + labels[i])
    for code in ("1100", "0011"):
        for static in (False, True):
            b = Logic()
            b.press()
            b.set(code)
            b.run(30)
            b.beating = False
            b.host = static
            b.run(240)
            b.check((0, 0, 0))
            assert not b.armed()
            b.beating = True
            b.run(450)
            b.check((0, 0, 0))
            assert not b.armed()
            b.set("0000")
            b.run(180)
            b.press()
            assert b.armed()
            cases.append("host-stopped-" + code + "-" + str(static))
        b = Logic()
        b.press()
        b.set(code)
        b.run(30)
        b.power = False
        b.run(40)
        b.check((0, 0, 0))
        b.arm = True
        b.power = True
        b.run(350)
        b.check((0, 0, 0))
        assert not b.armed()
        cases.append("brownout-held-arm-" + code)
    for i in range(2):
        b = Logic()
        b.press()
        b.set("1100")
        b.run(30)
        b.pilots[i] = False
        b.run(25)
        b.check((0, 0, 0))
        assert not b.armed()
        b.pilots[i] = True
        b.set("0000")
        b.run(300)
        b.set("0011")
        b.run(30)
        b.check((0, 0, 0))
        assert not b.armed()
        cases.append("field-pilot-open-or-short-" + str(i))
    return cases


def physical_panels(parts, w):
    for ref, d in PARTS.items():
        for pn, (_, net) in d["pins"].items():
            actual = w[ref].get(pn, "")
            assert (
                actual == net
                if net != "-"
                else not actual or actual.startswith("unconnected-")
            ), (ref, pn, net, actual)
    assert [(w["J5"][str(i)], w["J5"][str(i + 1)]) for i in (1, 3, 5, 7)] == [
        ("FB_" + ch + "1", "FB_" + ch + "2") for ch in labels
    ]
    for i, ch in enumerate(labels, 1):
        k = w["K" + str(i)]
        assert (k["11"], k["12"]) == ("FB_" + ch + "1", "FB_" + ch + "2") and k[
            "31"
        ] == ("X", "Y", "E", "E")[i - 1] + "_LOAD"
        assert (k["21"], k["22"], k["63"], k["64"]) == (
            "COIL12",
            "OFF_RAW_" + ch,
            "COIL12",
            "ON_RAW_" + ch,
        )
    for r1, r2, a in (("J6", "J7", "X"), ("J8", "J9", "Y"), ("J10", "J11", "E")):
        motor = 5
        for i in range(1, len(w[r1]) + 1):
            if i != motor:
                assert same(w, (r1, i), (r2, i)) == w[r1][str(i)]
        assert (w[r1]["5"], w[r2]["5"]) == (a + "_SOURCE", a + "_LOAD")
    assert (
        len({w["J7"]["2"], w["J9"]["2"], w["J11"]["2"], w["J11"]["6"], "CTRL_0V"}) == 5
    )


def network(spice):
    """SPICE DC and RC models built from the exported relay pins and resistor endpoints."""
    parts, w = xml(REVIEW / "wiring.xml")
    rows = []
    for ax, contacts, cval, current in [
        ("X", ((1, 43, 44), (2, 43, 44)), 100e-6, 0.28),
        ("Y", ((1, 53, 54), (2, 53, 54)), 100e-6, 0.28),
        ("E", ((3, 43, 44), (4, 43, 44)), 1000e-6, 1.95),
    ]:
        for failed in (None, *[i[0] for i in contacts]):
            where = lambda x: "0" if x == ax + "_RTN" else x
            deck = [
                f"Dock {ax} pinned circuit; full-current DC loss then unloaded RC discharge",
                ".model contact SW(RON=0.100 ROFF=1e10 Vt=0.5 Vh=0.01)",
                "Vcmd drive 0 PWL(0 1 1m 1 1.001m 0)",
                "Vnot released 0 PWL(0 0 1m 0 1.001m 1)",
                "Von on 0 1",
                "Voff off 0 0",
                f"Vsrc {ax}_SOURCE 0 12",
                f"Cload {ax}_LOAD 0 {cval}",
                f"Iload {ax}_LOAD 0 PWL(0 {current} 1m {current} 1.001m 0)",
            ]
            for k, p, n in contacts:
                km = w[f"K{k}"]
                deck.append(
                    f"Smain{k} {km[str(p)]} {km[str(n)]} "
                    + ("on" if k == failed else "drive")
                    + " 0 contact"
                )
            for k in range(1, 5):
                km = w[f"K{k}"]
                if km["31"] == ax + "_LOAD":
                    deck.append(
                        f"Sbleed{k} {km['31']} {km['32']} "
                        + ("off" if k == failed else "released")
                        + " 0 contact"
                    )
            for r, pp in parts.items():
                if (
                    r.startswith("R")
                    and w[r].get("2") == ax + "_RTN"
                    and pp in ("680R 1W", "22R 10W", "47R 5W")
                ):
                    deck.append(
                        f"{r} {where(w[r]['1'])} {where(w[r]['2'])} {pp.split('R')[0]}"
                    )
            deck.extend(
                [
                    ".tran 20u 220m",
                    f".meas tran v_on FIND V({ax}_LOAD) AT=.0005",
                    f".meas tran t9 WHEN V({ax}_LOAD)=9 FALL=1",
                    f".meas tran t1 WHEN V({ax}_LOAD)=1 FALL=1",
                    ".end",
                ]
            )
            text = "\n".join(deck) + "\n"
            case = f"{ax}-" + ("healthy" if failed is None else f"weld-K{failed}")
            (REVIEW / (case + ".cir")).write_text(text)
            p = subprocess.run(
                [spice, "-b", str(REVIEW / (case + ".cir"))],
                text=True,
                capture_output=True,
                check=True,
            )
            measures = {}
            for name in ("v_on", "t9", "t1"):
                m = re.search(r"^" + name + r"\s*=\s*([0-9.eE+-]+)", p.stdout, re.M)
                assert m, (case, p.stdout[-1200:])
                measures[name] = float(m[1])
            assert (
                11.55 < measures["v_on"] < 12
                and 0.001 < measures["t9"] < measures["t1"] < 0.19
            )
            rows.append(
                dict(
                    axis=ax,
                    case=case,
                    capacitance_uF=round(cval * 1e6),
                    upstream_held_V=12,
                    load_A_before_open=current,
                    closed_output_V=measures["v_on"],
                    to_9V_after_break_ms=round((measures["t9"] - 0.001) * 1000, 3),
                    to_1V_after_break_ms=round((measures["t1"] - 0.001) * 1000, 3),
                    spice_deck_sha256=sha(REVIEW / (case + ".cir")),
                )
            )
    return rows


def pilots(parts, w):
    """Check threshold references from actual Eeschema net connections at resistor tolerance corners."""
    records = []
    for n in ("CMD", "FB"):
        raw = "PILOT_" + n
        ref = next(r for r in parts if parts[r] == "TLV1702ID" and w[r]["3"] == raw)
        assert (w[ref]["2"], w[ref]["5"], w[ref]["6"], w[ref]["1"], w[ref]["7"]) == (
            "PILOT_LO",
            "PILOT_HI",
            raw,
            raw + "_OK",
            raw + "_OK",
        )

        def resistor(na, nb):
            return next(
                parts[r]
                for r in w
                if r.startswith("R") and {w[r]["1"], w[r]["2"]} == {na, nb}
            )

        assert resistor("COIL12", raw) == "2.2k 1%"
        assert all(
            resistor(*pair) == "10k 1%"
            for pair in (
                ("COIL12", "PILOT_HI"),
                ("PILOT_HI", "PILOT_LO"),
                ("PILOT_LO", "CTRL_0V"),
            )
        )
        worst = 12.0
        samples = 0
        for vs in (11.4, 12.6):
            for vals in product((0.99, 1.01), repeat=5):
                bias, rr1, rr2, rr3, end = vals
                low = vs * rr3 / (rr1 + rr2 + rr3)
                high = vs * (rr2 + rr3) / (rr1 + rr2 + rr3)
                actual = vs * end / (bias + end)
                assert 0 < low < actual < high < vs
                worst = min(worst, actual - low, high - actual, low, vs - high)
                samples += 1
        records.append(
            dict(
                connector=n,
                nominal_V=[0, 6, 12],
                input_codes=["short-low", "healthy", "open-or-short-high"],
                resistor_corner_tests=samples,
                min_healthy_or_fault_margin_V=round(worst, 4),
            )
        )
    return records


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--kicad",
        default="kicad-cli",
        help="CLI, or space-delimited environment wrapper and CLI",
    )
    p.add_argument("--ngspice", default="ngspice")
    a = p.parse_args()

    def kc(*args):
        subprocess.run([*a.kicad.split(), *args], check=True)

    sch = P / "dock-interposer.kicad_sch"
    net = REVIEW / "wiring.xml"
    kc(
        "sch",
        "erc",
        "--exit-code-violations",
        "--format",
        "json",
        "-o",
        str(REVIEW / "erc.json"),
        str(sch),
    )
    kc("sch", "export", "netlist", "--format", "kicadxml", "-o", str(net), str(sch))
    kc("sch", "export", "pdf", "-o", str(REVIEW / "wiring.pdf"), str(sch))
    parts, pins = xml(net)
    physical_panels(parts, pins)
    results = dict(
        schema="triact.dock-interposer/1",
        source="design_and_simulation",
        physical_tests=False,
        existing_hardware=hardware(a.kicad.split()),
        schematic_sha256=sha(sch),
        wiring_csv_sha256=sha(P / "connections.csv"),
        components=len(parts),
        connected_nets=len(
            {
                v
                for ns in pins.values()
                for v in ns.values()
                if not v.startswith("unconnected-")
            }
        ),
        erc_violations=sum(
            len(s["violations"])
            for s in json.loads((REVIEW / "erc.json").read_text())["sheets"]
        ),
        logic_cases=logic_tests(),
        pilot_windows=pilots(parts, pins),
        power=network(a.ngspice),
    )
    (REVIEW / "verification.json").write_text(json.dumps(results, indent=2) + "\n")
    print(
        results["components"],
        "components;",
        len(results["logic_cases"]),
        "control cases;",
        len(results["power"]),
        "SPICE runs;",
        results["erc_violations"],
        "ERC violations.",
    )
