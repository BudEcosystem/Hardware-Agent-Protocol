"""Reopen DS1's wiring, exercise its actual C and light/relay paths and link to DM1."""

from __future__ import annotations
import argparse, csv, ctypes, hashlib, importlib.util, itertools, json, re, subprocess, sys, tempfile
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET
import circuit
from host import Supervisor

P = Path(__file__).resolve().parent


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def loadfile(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def netlist(p):
    root = ET.parse(p)
    parts = {
        c.get("ref"): c.findtext("value") for c in root.findall("./components/comp")
    }
    w = defaultdict(dict)
    for n in root.findall("./nets/net"):
        for node in n:
            w[node.get("ref")][int(node.get("pin"))] = n.get("name").lstrip("/")
    return parts, w


def comp(lib):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        s = tmp / "shim.c"
        s.write_text("""#include "link.h"
static struct ds s; static struct link e;
void reset(unsigned now){ds_init(&s,now);e=(struct link){.uid=0x1234,.boot=0xaaa};}
unsigned tick(unsigned i,unsigned key,unsigned arm,unsigned pg,unsigned t){return ds_tick(&s,i,key,arm,pg,t);}
void request(unsigned m,unsigned p,unsigned t){ds_request(&s,m,p,t);}
unsigned phase(void){return s.phase;} unsigned fault(void){return s.fault;}
int frame(char *msg,char *out,unsigned t,unsigned in,unsigned long long nonce){return ds_frame(&e,&s,msg,out,150,t,in,nonce);}
""")
        files = (
            [s, P / "policy.c", P / "link.c"]
            if lib == "ds"
            else [s, P.parent / "dock-motor/stroke.c"]
        )
        if lib == "dm":
            s.write_text(
                '#include "stroke.h"\nstatic struct stroke s; void reset(unsigned now){stroke_init(&s,now);} unsigned tick(unsigned n,unsigned i){return stroke_tick(&s,n,i);} int state(void){return s.state;}'
            )
        directory = P if lib == "ds" else P.parent / "dock-motor"
        target = tmp / "bench.so"
        subprocess.run(
            [
                "cc",
                "-fPIC",
                "-shared",
                "-std=c11",
                "-O2",
                "-Wall",
                "-Werror",
                "-I",
                str(directory),
                *[str(f) for f in files],
                "-o",
                str(target),
            ],
            check=True,
        )
        return ctypes.CDLL(str(target))


class Wiring:
    def __init__(self):
        self.parts, self.w = netlist(P / "review/wiring.xml")
        with (P / "connections.csv").open() as f:
            for row in csv.DictReader(f):
                if row["Net"] != "-":
                    assert self.w[row["Reference"]][int(row["Pin"])] == row["Net"]
        # Actual IC number-order, output transistors and isolated terminals.
        gates = {}
        for r, mpn in self.parts.items():
            if mpn not in ("SN74HC32N", "SN74HC08N", "SN74HC14N"):
                continue
            windows = (
                [(1, 2), (3, 4), (5, 6), (9, 8), (11, 10), (13, 12)]
                if mpn == "SN74HC14N"
                else [(1, 2, 3), (4, 5, 6), (9, 10, 8), (12, 13, 11)]
            )
            for pins in windows:
                *ins, out = [self.w[r][i] for i in pins]
                if not out.startswith("unconnected-"):
                    gates[out] = (mpn, ins)
        self.gates = []
        while gates:
            done = []
            for out, (mpn, ins) in gates.items():
                if not any(n in gates for n in ins):
                    self.gates.append((mpn, out, ins))
                    done.append(out)
            assert done, "digital cycle"
            for out in done:
                del gates[out]
        (self.ff,) = [self.w[r] for r, v in self.parts.items() if v == "SN74HC74N"]
        self.reset()
        self.led = []
        for idx, name in enumerate(circuit.names, 1):
            relay = "K" + str(idx)
            a = self.w[relay]
            (q,) = [
                r
                for r, v in self.parts.items()
                if v.startswith("AOS AO3400A") and self.w[r][3] == a[2]
            ]
            assert (
                self.w[q][2] == "DS_0"
                and a[3] == "SW1_" + name
                and a[4] == "SW2_" + name
            )
            self.led.append(self.w[q][1])
        bits = circuit.inputs + ["DS_3V3", "DS_0", "DS_3V3"]
        regs = [r for r, v in self.parts.items() if v == "SN74HC165N"]
        q = "SR_DATA"
        for i in range(4):
            (r,) = [r for r in regs if self.w[r][9] == q]
            assert [self.w[r][j] for j in [11, 12, 13, 14, 3, 4, 5, 6]] == bits[
                8 * i : 8 * i + 8
            ]
            q = self.w[r][10]
        assert q == "DS_0"
        for j, name in enumerate(circuit.names[4:9]):
            assert [self.w["J24"][2 * j + k] for k in [1, 2]] == [
                "SW1_" + name,
                "SW2_" + name,
            ]
        for j, name in enumerate(circuit.names[:4]):
            assert [self.w["J22"][2 * j + k] for k in [1, 2]] == [
                "SW1_" + name,
                "SW2_" + name,
            ]
        # One direct load return per isolated 12-V source and mechanically remote EOL.
        for j, name in enumerate(circuit.rails):
            conn = "J" + str(4 + 2 * j)
            ps = "PS" + str(j + 1)
            assert self.w[conn][2] == self.w[ps][6]
            (end,) = [
                r
                for r, value in self.parts.items()
                if "10.0k 1% EOL at load" in value and self.w[r][2] == self.w[conn][1]
            ]
            assert self.w[end][1] == self.w["J" + str(3 + 2 * j)][1]
        assert len({self.w[r][6] for r in self.parts if r.startswith("PS")}) == 9

    def reset(self):
        self.edges = [False, False]
        self.q = [False, False]

    def outputs(self, raw, cmd, wd=True, key=True, pg=True):
        v = {"DS_3V3": 1, "DS_0": 0, "PG": pg, "KEY": key, "HOST_LIVE": wd}
        for name, val in raw.items():
            if name in circuit.loader:
                v[name] = val
            else:
                v[name + "_NC"] = not val
        for i, name in enumerate(circuit.names):
            v["CMD_" + name] = bool(cmd & (1 << i))
        for pass_number in range(2):
            v[self.ff[5]], v[self.ff[9]] = self.q
            for op, out, ins in self.gates:
                v[out] = (
                    not v[ins[0]]
                    if op == "SN74HC14N"
                    else (
                        v[ins[0]] and v[ins[1]]
                        if op == "SN74HC08N"
                        else v[ins[0]] or v[ins[1]]
                    )
                )
            if pass_number == 0:
                for j, (clr, clk, d) in enumerate([(1, 3, 2), (13, 11, 12)]):
                    clock = v[self.ff[clk]]
                    if not v[self.ff[clr]]:
                        self.q[j] = False
                    elif clock and not self.edges[j]:
                        self.q[j] = bool(v[self.ff[d]])
                    self.edges[j] = clock
        return sum(1 << j for j, k in enumerate(self.led) if v[k])


def normal():
    x = dict.fromkeys(circuit.inputs, False)
    for name in [
        "CLEAR",
        "RETRACT",
        "READER_OK",
        *circuit.rails,
        *[n + "_RETURN" for n in circuit.mirrors],
        "X_CLEAR",
        "CLIP_C",
        "GATE_C",
        "Z_LOCK",
        "FOCUS_PARK",
        "CHAIN",
        "LOADER_OK",
    ]:
        x[name] = True
    return x


def word(x):
    return sum(1 << j for j, n in enumerate(circuit.inputs) if x[n])


def mask(*names):
    return sum(1 << circuit.names.index(n) for n in names)


class Bench:
    def __init__(self, lib, b, start=0):
        b.reset()
        self.lib = lib
        self.b = b
        self.x = normal()
        self.t = start
        self.lib.reset(start)
        self.mode = 0
        self.flags = 63
        self.cmd = 0
        self.dry = 0
        self.arm = False
        self.key = True
        self.pg = True
        self.live = True
        self.wd = True
        self.req()

    def req(self):
        self.lib.request(self.mode, self.flags, self.t)

    def tick(self, dt=1):
        while dt > 20 and self.live:
            self.tick(20)
            dt -= 20
        self.t += dt
        if self.live:
            self.req()
        self.cmd = self.lib.tick(word(self.x), self.key, self.arm, self.pg, self.t)
        self.dry = self.b.outputs(self.x, self.cmd, self.wd, self.key, self.pg)
        return self.dry

    def arm_ready(self, full_dwell=True):
        self.tick()
        self.tick(400)
        self.arm = True
        self.tick()
        self.arm = False
        self.tick()
        assert self.lib.phase() == 1
        if full_dwell:
            self.tick(2100)

    def settled(self):
        self.mode = 0
        self.tick()
        self.tick()
        self.tick(355)

    def pin_ready(self):
        self.arm_ready()
        self.tick(31000)
        self.mode = 3
        self.tick()
        assert self.dry == mask("RUN", "MS", "HEALTH")
        self.tick(61)
        assert self.dry == mask("RUN", "MS", "SEAT", "HEALTH")


def frontends():
    toler = [0.99, 1.01]

    def window(lo, hi, src):
        return lo[1] / sum(lo) * src, hi[1] / sum(hi) * src

    corners = 0
    off_upper = -1
    min_margin = 1e6
    for src, *f in itertools.product([11.4, 12.6], *([toler] * 7)):
        pull, bottom, remote = 100e3 * f[0], 10e3 * f[1], 10e3 * f[2]
        low, high = window(
            (301e3 * f[3], 10e3 * f[4]), (140e3 * f[5], 10e3 * f[6]), src
        )
        for drain in (0, 680):
            path = remote + drain
            sense = lambda volts: (src / pull + volts / path) / (
                1 / pull + 1 / bottom + 1 / path
            )
            dead = sense(0)
            live = sense(1)
            broken = src * bottom / (bottom + pull)
            assert (
                low + 0.015 < dead < high - 0.015
                and live > high + 0.015
                and broken > high + 0.015
                and low > 0.015
            )
            # Input at which any permissive comparator with conservative ±15mV
            # threshold uncertainty can still call the observed terminal dead.
            upper = (
                (high + 0.015) * (1 / pull + 1 / bottom + 1 / path) - src / pull
            ) * path
            off_upper = max(off_upper, upper)
            min_margin = min(
                min_margin, dead - low, high - dead, live - high, broken - high
            )
            corners += 1
    margins = []
    for src, *f in itertools.product([11.4, 12.6], *([toler] * 7)):
        pull, series, across = [a * b for a, b in zip([2700, 1000, 10000], f[:3])]
        closed = src * series / (pull + series)
        opened = src * (series + across) / (pull + series + across)
        lo1, hi1 = window(
            (39000 * f[3], 10000 * f[4]), (20000 * f[5], 10000 * f[6]), src
        )
        lo2, hi2 = window((3300 * f[3], 10000 * f[4]), (1800 * f[5], 10000 * f[6]), src)
        margin = min(
            closed - lo1, hi1 - closed, opened - lo2, hi2 - opened, lo1, src - hi2
        )
        assert margin > 0.015
        margins.append(margin)
    return {
        "rail_corners": corners,
        "rail_min_margin_V_before_15mV_allowance": min_margin,
        "max_rail_V_still_accepted_with_15mV_allowance": off_upper,
        "mirror_corners": len(margins),
        "mirror_min_margin_V": min(margins),
    }


def functional(lib, b):
    cases = {}
    for changed in (
        circuit.rails
        + [n + "_RETURN" for n in circuit.mirrors]
        + [
            "FOCUS_PARK",
            "CHAIN",
            "READER_OK",
            "LOADER_OK",
            "X_CLEAR",
            "CLIP_C",
            "GATE_C",
            "Z_LOCK",
        ]
    ):
        f = Bench(lib, b)
        f.pin_ready()
        f.x[changed] = False
        assert not b.outputs(f.x, f.cmd) & mask("SEAT", "HOME", "RUN", "MS", "MH"), (
            changed
        )
        f.tick()
        assert f.lib.phase() == 7 and f.dry == 0, changed
        cases["during stroke loss of " + changed] = (
            "hard-gated now and controller tripped"
        )
    for name, changes in [
        ("break before make tail", {"RETRACT": False}),
        ("break before make receiver", {"CLEAR": False}),
        ("short across engaged and clear", {"SEATED": True}),
        ("opposite X sensor", {"X_STAGE": True}),
        ("opposite clip sensor", {"CLIP_O": True}),
        ("opposite comb sensor", {"GATE_O": True}),
        ("opposite brake sensor", {"Z_FREE": True}),
    ]:
        f = Bench(lib, b)
        f.pin_ready()
        f.x.update(changes)
        assert not b.outputs(f.x, f.cmd) & mask("RUN", "SEAT", "HOME")
        f.tick()
        assert f.dry == 0
        cases[name] = "fail off"
    f = Bench(lib, b)
    f.arm_ready()
    f.mode = 1
    f.tick()
    assert f.dry == mask("XA", "XB", "HEALTH")
    f.tick(130)
    assert f.dry == 0
    cases["commanded group never picks"] = "fault at 120 ms"
    for relay in circuit.mirrors:
        f = Bench(lib, b)
        f.x[relay + "_RETURN"] = False
        f.x[relay + "_PICK"] = True
        f.tick()
        f.tick(400)
        f.arm = True
        f.tick()
        assert f.dry == 0
        cases["welded before arm " + relay] = "no outputs"
    f = Bench(lib, b)
    f.arm_ready()
    f.mode = 1
    f.tick()
    f.mode = 2
    f.tick()
    assert f.dry == 0
    cases["direct XY to loader"] = "all off, physical rearm"
    f = Bench(lib, b)
    f.arm_ready()
    f.mode = 3
    f.tick()
    assert f.dry == 0
    cases["motor cooldown"] = "early command refused and not queued"
    f = Bench(lib, b)
    f.arm_ready()
    f.tick(31000)
    f.mode = 3
    f.flags = 7
    f.tick()
    assert f.dry == 0
    cases["absent approach registration"] = "no motor grant"
    f = Bench(lib, b)
    f.pin_ready()
    f.tick(1480)
    assert f.dry == 0
    cases["no departure"] = "independent supervisor cutoff"
    f = Bench(lib, b)
    f.pin_ready()
    f.x.update(RETRACT=False, AWAY=True)
    f.tick(200)
    f.tick(9300)
    assert f.dry == 0
    cases["jam in travel"] = "absolute timeout"
    f = Bench(lib, b)
    f.pin_ready()
    f.live = False
    f.tick(81)
    assert f.dry == 0
    cases["owner stops updating"] = "firmware expired at 80 ms"
    f = Bench(lib, b)
    f.pin_ready()
    assert b.outputs(f.x, f.cmd, False) == 0
    cases["frozen MCU with unchanged outputs"] = (
        "timer expiry independently opens all ten"
    )
    f = Bench(lib, b)
    f.pin_ready()
    f.key = False
    f.tick()
    assert f.dry == 0
    cases["key removed"] = "all open"
    f = Bench(lib, b)
    f.arm_ready()
    f.pg = False
    f.tick()
    assert f.dry == 0
    f.pg = True
    f.arm = True
    f.tick(400)
    f.tick(401)
    assert f.dry == 0
    cases["brownout + held arm"] = "no restart"
    f = Bench(lib, b, 2**32 - 205)
    f.arm_ready()
    assert lib.phase() == 1
    cases["tick wrap"] = "physical arm after genuine all-off interval"
    for gap, ok in [(2099, False), (2100, True)]:
        f = Bench(lib, b)
        f.arm_ready(False)
        f.tick(gap - 2)
        f.mode = 1
        f.tick()
        assert bool(f.dry & mask("XA", "XB")) == ok
        cases["physical rearm then XY at " + str(gap) + " ms"] = (
            "admitted" if ok else "refused"
        )
        f = Bench(lib, b)
        f.arm_ready()
        f.mode = 1
        f.tick()
        f.mode = 0
        f.tick()
        assert not f.dry & mask("XA", "XB")
        f.tick(gap - 2)
        f.mode = 1
        f.tick()
        assert bool(f.dry & mask("XA", "XB")) == ok
        cases["XY rising to next rising at " + str(gap) + " ms"] = (
            "admitted" if ok else "refused"
        )
    f = Bench(lib, b)
    f.arm_ready()
    f.mode = 1
    f.tick()
    f.x["EXT_OFF"] = False
    assert not b.outputs(f.x, f.cmd) & mask("XA", "XB")
    f.x["EXT_OFF"] = True
    assert not b.outputs(f.x, f.cmd) & mask("XA", "XB")
    cases["raw hardware gap and restore inside one MCU sample during XY"] = (
        "cannot pick again with held command"
    )
    return cases


def protocol(lib, b):
    class Port:
        def __init__(self):
            self.now = 100
            self.count = 1
            self.reply = b""
            self.last = b""

        def write(self, line):
            self.last = line
            self.count += 1
            dst = ctypes.create_string_buffer(150)
            lib.frame(line.strip(), dst, self.now, 0, self.count)
            self.reply = dst.value + b"\n"

        def readline(self):
            return self.reply

    p = Port()
    lib.reset(0)
    owner = Supervisor(p, "0000000000001234", "0000000000000aaa")
    snap = owner.poll()
    owner.submit(snap, "off", 0)
    old = p.last
    p.write(old)
    assert b"REFUSED" in p.readline()
    snap = owner.poll()
    p.now += 60
    try:
        owner.submit(snap, "off", 0)
    except RuntimeError:
        pass
    else:
        raise AssertionError("late receipt")
    snap = owner.poll()
    owner.submit(snap, "off", 0)
    try:
        owner.submit(snap, "off", 0)
    except RuntimeError:
        pass
    else:
        raise AssertionError("host repeated nonce")
    for change in ["wrong uid", "wrong boot", "damaged CRC", "superseded challenge"]:
        owner.poll()
        issued = owner.active
        import zlib

        uid = "0" * 16 if change == "wrong uid" else issued.uid
        boot = "0" * 16 if change == "wrong boot" else issued.boot
        body = f"DS1 {uid} {boot} {issued.challenge} 0 00".encode()
        checksum = zlib.crc32(body) ^ (1 if change == "damaged CRC" else 0)
        if change == "superseded challenge":
            owner.poll()
        p.write(body + f" {checksum:08x}\n".encode())
        assert b"REFUSED" in p.readline(), change
    return [
        "owner off round trip",
        "replayed bytes",
        "MCU deadline",
        "owner nonce reuse",
        "wrong UID",
        "wrong boot",
        "CRC",
        "superseded nonce",
    ]


def external():
    old = sys.modules["circuit"]
    base = P.parent / "dock-interposer"
    try:
        sys.modules["circuit"] = loadfile("interposer_circuit", base / "circuit.py")
        bank = loadfile("interposer_verify", base / "verify.py").Logic()
    finally:
        sys.modules["circuit"] = old
    base = P.parent / "dock-motor"
    sys.path.insert(0, str(base))
    try:
        dm = loadfile("dm_check", base / "check.py")
    finally:
        sys.path.remove(str(base))
    return bank, dm.Bench(comp("dm"), dm.Circuit())


def linked(lib, b):
    bank, motor = external()
    f = Bench(lib, b)
    f.arm_ready()
    motor.tick(31500)
    motor.tick(28)
    bank.pilots = [True, True]
    bank.run(270)
    bank.press()
    assert bank.armed()
    trace = []

    def mirror_and_rails():
        for j, n in enumerate(circuit.mirrors):
            f.x[n + "_RETURN"] = not bank.known[j]
            f.x[n + "_PICK"] = bank.known[j]
        x, y, e = bank.outputs()
        f.x.update(
            X_OFF=not x,
            Y_OFF=not y,
            EXT_OFF=not e,
            CND_OFF=not (x and condenser_local_grant),
        )

    def contacts():
        bank.pilots = [bool(f.dry & mask("HEALTH")), True]
        bank.cmd = [bool(f.dry & (1 << j)) for j in range(4)]
        motor.set(
            **{
                m: bool(f.dry & (1 << j))
                for j, m in enumerate(
                    ["RUN_OK", "SEAT_REQ", "HOME_REQ", "MORE_SEAT", "MORE_HOME"], 4
                )
            }
        )

    def advance(n, step=10, bank_time=False):
        while n:
            dt = min(n, step)
            f.tick(dt)
            contacts()
            motor.tick(dt)
            if bank_time:
                bank.run(dt)
                mirror_and_rails()
            n -= dt

    def save(what):
        trace.append(
            dict(
                phase=what,
                time_ms=f.t,
                ds_outputs=f.dry,
                motor_direction=motor.drive,
                relay_made=bank.known.copy(),
                stage_rails_may_energize=list(bank.outputs()),
                off_witnesses=[f.x[k] for k in circuit.rails],
            )
        )

    condenser_local_grant = False
    f.mode = 1
    advance(150, bank_time=True)
    assert bank.outputs() == (True, True, False) and f.lib.phase() == 2
    condenser_local_grant = True
    mirror_and_rails()
    f.x["FOCUS_PARK"] = False
    advance(20)
    assert not f.x["CND_OFF"] and f.dry == mask("XA", "XB", "HEALTH")
    save("xy-selected, independent condenser grant, loader motor off")
    f.x["FOCUS_PARK"] = True
    f.mode = 0
    advance(180, bank_time=True)
    assert bank.outputs() == (False, False, False)
    advance(31000, 20)
    save("all four actual load witnesses off after neutral")
    f.mode = 3
    advance(90, 2)
    assert motor.drive == 1, f.lib.phase()
    f.x.update(RETRACT=False, AWAY=True)
    advance(600, 10)
    save("locating pin, no group power")
    advance(6900, 10)
    f.x.update(CLEAR=False, SEATED=True)
    advance(15, 1)
    assert motor.drive == 0 and f.lib.phase() == 6
    save("coded seat before EXT")
    f.mode = 0
    advance(400)
    f.mode = 2
    advance(155, bank_time=True)
    assert bank.outputs() == (False, False, True)
    f.x.update(X_CLEAR=False, CLIP_C=False, CLIP_O=True)
    advance(30)
    assert f.dry == mask("EA", "EB", "HEALTH")
    save("loader transfer with pin physically seated")
    f.x.update(X_CLEAR=True, CLIP_C=True, CLIP_O=False)
    f.mode = 0
    advance(180, bank_time=True)
    advance(31000, 20)
    f.mode = 4
    advance(90, 2)
    assert motor.drive == -1, (f.lib.phase(), motor.lib.state())
    reverse_start = {
        "time_ms": f.t,
        "motor_direction": motor.drive,
        "all_four_proved_off": all(f.x[n] for n in circuit.rails),
    }
    f.x.update(CLEAR=True, SEATED=False)
    advance(7500, 10)
    f.x.update(RETRACT=True, AWAY=False)
    advance(15, 1)
    assert not motor.drive and f.lib.phase() == 6
    save("independent tail home after reverse drive")
    trace[-1]["withdrawal_at_start"] = reverse_start
    f.mode = 0
    advance(400)
    f.mode = 1
    advance(155, bank_time=True)
    assert bank.outputs() == (True, True, False)
    save("restored XY after neutral")
    return trace


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument(
        "--compare-target",
        type=Path,
        action="append",
        default=[],
        help="Independently rebuilt RP2040 binary to compare",
    )
    a = ap.parse_args()
    b = Wiring()
    lib = comp("ds")
    assert not any(
        s["violations"]
        for s in json.loads((P / "review/erc.json").read_text())["sheets"]
    )
    cases = functional(lib, b)
    data = {
        "scope": "Bench-only DS1 electronics, production C and exported netlists; no physical hardware was exercised. Electrical crossings and timing are models. The nominal transfer assumes uninterrupted legal code transitions and a separate simulated local grant for AX09.",
        "cases": cases,
        "protocol": protocol(lib, b),
        "analogue": frontends(),
        "linked": linked(lib, b),
        "input_bit_order": circuit.inputs,
        "output_bit_order": circuit.names,
    }
    fns = [
        "CMakeLists.txt",
        "policy.c",
        "policy.h",
        "link.c",
        "link.h",
        "pico.c",
        "host.py",
        "circuit.py",
        "draw.py",
        "verify.py",
        "dock-supervisor.kicad_sch",
        "parts.csv",
        "connections.csv",
        "review/wiring.xml",
        "review/wiring.pdf",
        "review/erc.json",
        "review/Dock-supervisor-rp2040.bin",
        "../dock-motor/stroke.c",
        "../dock-motor/check.py",
        "../dock-motor/review/wiring.xml",
        "../dock-interposer/verify.py",
        "../dock-interposer/review/wiring.xml",
        "../dock-reader/connections.csv",
        "../../loader/electronics/connections.csv",
    ]
    data["sha256"] = {fn: sha(P / fn) for fn in fns}
    if a.compare_target:
        assert len({path.resolve() for path in a.compare_target}) == len(
            a.compare_target
        )
        sealed = data["sha256"]["review/Dock-supervisor-rp2040.bin"]
        for path in a.compare_target:
            assert sha(path) == sealed
        data["independent_target_comparison"] = {
            "builds": len(a.compare_target),
            "sha256": sealed,
            "byte_identical": True,
        }
    if a.write:
        (P / "review/verification.json").write_text(json.dumps(data, indent=2) + "\n")
    print(
        len(cases),
        "control cases,",
        len(data["protocol"]),
        "protocol checks,",
        len(data["linked"]),
        "linked phases; monitored off upper",
        data["analogue"]["max_rail_V_still_accepted_with_15mV_allowance"],
    )


if __name__ == "__main__":
    main()
