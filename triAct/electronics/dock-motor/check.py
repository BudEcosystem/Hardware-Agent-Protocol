"""Run the production C state machine against logic reconstructed from the KiCad netlist."""

from chop import sweep
import argparse
import csv
import ctypes
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path
import xml.etree.ElementTree as ET

P = Path(__file__).resolve().parent


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(ok, why):
    if not ok:
        raise AssertionError(why)


class Circuit:
    def __init__(self):
        self.w = {}
        for group in ET.parse(P / "review/wiring.xml").findall(".//nets/net"):
            net = group.attrib["name"].lstrip("/")
            for node in group:
                self.w[node.attrib["ref"], int(node.attrib["pin"])] = net
        with (P / "connections.csv").open() as f:
            for row in csv.DictReader(f):
                if row["Net"] != "-":
                    require(
                        self.w[row["Reference"], int(row["Pin"])] == row["Net"], row
                    )
        self.gpios = {}
        for node in ET.parse(P / "review/wiring.xml").findall(
            './/nets/net/node[@ref="U6"]'
        ):
            nm = node.attrib.get("pinfunction", "")
            if nm.startswith("GP"):
                self.gpios[int(nm[2:])] = self.w["U6", int(node.attrib["pin"])]
        self.gates = []
        for ref in ["U7", "U8", "U9", "U10", "U11"]:
            pins = (
                [(1, 2, 3), (4, 5, 6), (9, 10, 8), (12, 13, 11)]
                if ref != "U8"
                else [(1, 2), (3, 4), (5, 6), (9, 8), (11, 10), (13, 12)]
            )
            for group in pins:
                nets = [self.w.get((ref, i), "NC") for i in group]
                self.gates.append((ref, *nets))


class Bench:
    def __init__(self, lib, board):
        self.lib = lib
        self.b = board
        self.t = 0
        self.n = {
            "LOGIC_3V3": True,
            "MOTOR_0V": False,
            "RUN_OK": True,
            "VM_OK": True,
            "DRV_OK": True,
            "WINDOW": False,
            "MORE_SEAT": True,
            "MORE_HOME": False,
        }
        self.edge = False
        self.end = -1
        self.clocks = [False, False]
        self.strokes = []
        self.drive = 0
        self.reset()

    def reset(self):
        self.lib.reset(self.t)
        self.outputs(0)
        self.solve()

    def outputs(self, d):
        for pin in [10, 11, 12]:
            self.n[self.b.gpios[pin]] = bool(d & (1 << pin))

    def solve(self):
        v = self.n
        w = self.b.w
        for gate in self.b.gates:
            ref, *nets = gate
            if ref == "U8":
                v[nets[-1]] = not v.get(nets[0], False)
            else:
                a, b = (v.get(n, False) for n in nets[:2])
                v[nets[-1]] = (a or b) if ref == "U7" else (a and b)
            if ref == "U7" and nets[-1] == w["U5", 1]:
                inp = v[nets[-1]]
                if inp and not self.edge and self.t >= self.end:
                    self.end = self.t + 10444
                self.edge = inp
                v[w["U5", 6]] = self.t < self.end
        for index, (clr, clk, d, q) in enumerate([(1, 3, 2, 5), (13, 11, 12, 9)]):
            rising = v.get(w["U12", clk], False)
            if not v.get(w["U12", clr], False):
                v[w["U12", q]] = False
            elif rising and not self.clocks[index]:
                v[w["U12", q]] = v[w["U12", d]]
            self.clocks[index] = rising
        f, b = v[w["U3", 11]], v[w["U3", 12]]
        require(not (f and b), "two drive inputs")
        drive = int(f) - int(b)
        if drive != self.drive:
            self.strokes.append((self.t, drive))
            self.drive = drive

    def tick(self, count=1, cpu=True):
        # Skip time only where the held digital inputs are identical and the controller
        # is in its 30-second off interval, or hardware cutoff with simulated MCU frozen.
        if count > 4000 and (not cpu or self.lib.state() == 0 and not self.drive):
            front = min(count, 3)
            self.tick(front, cpu)
            if not cpu or self.lib.state() == 0:
                self.t += count - front - 1
                self.tick(1, cpu)
                return
            count -= front
        for _ in range(count):
            self.t += 1
            self.solve()
            if cpu:
                inp = sum(
                    (1 << pin)
                    for pin, net in self.b.gpios.items()
                    if self.n.get(net, False)
                )
                self.outputs(self.lib.tick(self.t, inp))
                self.solve()

    def set(self, **nets):
        self.n.update(nets)
        self.solve()


def exercise(lib, b):
    cases = {}

    def ready(**nets):
        f = Bench(lib, b)
        f.set(**nets)
        f.tick(30102)
        f.tick(25)
        return f

    def starting():
        f = ready()
        f.set(SEAT_REQ=True)
        f.tick(10)
        require(f.drive == 1, "expected seat")
        return f

    def fault(name, field):
        f = starting()
        f.set(MORE_HOME=True)
        f.tick()
        f.set(**{field: False})
        require(f.drive == 0, name + " asynchronous loss")
        f.set(**{field: True})
        f.tick(4)
        require(f.drive == 0 and lib.state() == 6, name + " sticky stop")
        cases[name] = f.strokes

    f = ready()
    for home in (False, True):
        req = "HOME_REQ" if home else "SEAT_REQ"
        opposite = "MORE_SEAT" if home else "MORE_HOME"
        limit = "MORE_HOME" if home else "MORE_SEAT"
        f.set(**{req: True})
        f.tick(700)
        require(f.drive == (-1 if home else 1), "normal start")
        f.set(**{opposite: True})
        f.tick(6890)
        f.set(**{limit: False})
        require(f.drive == 0, "hard terminal")
        f.tick(3)
        f.set(**{req: False})
        f.tick(10500)
        f.tick(30102)
        f.tick(25)
        require(lib.state() == 1, "ready after cooldown")
    cases["both strokes at assumed 7.59 s coded-contact endpoint"] = f.strokes
    for name, field in [
        ("run contact", "RUN_OK"),
        ("6V fault", "VM_OK"),
        ("bridge fault", "DRV_OK"),
        ("request opened", "SEAT_REQ"),
    ]:
        fault(name, field)
    f = starting()
    f.set(HOME_REQ=True)
    f.set(HOME_REQ=False)
    f.tick(2)
    require(not f.drive and lib.state() == 6, "both-direction collision")
    cases["conflicting requests below sample"] = f.strokes
    f = starting()
    f.set(MORE_HOME=True)
    f.tick()
    f.set(MORE_SEAT=False)
    f.set(MORE_SEAT=True)
    f.tick()
    require(not f.drive and lib.state() == 6, "limit pulse revived")
    cases["limit bounced before firmware sampled"] = f.strokes
    f = starting()
    f.tick(1550)
    require(not f.drive and lib.state() == 6, "jam on departure")
    cases["jam before leaving original contact"] = f.strokes
    f = starting()
    f.set(MORE_HOME=True)
    f.tick(9500)
    require(not f.drive and lib.state() == 6, "blocked pin timeout")
    f.set(SEAT_REQ=False)
    f.tick(90000)
    f.set(SEAT_REQ=True)
    f.tick(25)
    require(not f.drive, "fault repeated")
    cases["blocked after departure and repeated request"] = f.strokes
    f = starting()
    f.set(MORE_HOME=True)
    f.tick(50)
    f.set(MORE_HOME=False)
    f.tick()
    require(not f.drive and lib.state() == 6, "contact went backwards")
    cases["returned to start during motion"] = f.strokes
    f = ready(SEAT_REQ=True)
    f.tick(60200)
    require(not f.strokes and lib.state() == 0, "held at boot")
    cases["already held at boot"] = f.strokes
    f = ready()
    f.set(RUN_OK=False, SEAT_REQ=True)
    f.tick(1)
    f.set(RUN_OK=True)
    f.tick(30102)
    require(not f.strokes, "late permit")
    cases["late permit"] = f.strokes
    f = ready(RUN_OK=False)
    f.set(RUN_OK=True, SEAT_REQ=True)
    f.tick(80)
    require(not f.strokes, "coincident permit and request")
    cases["same-sample unproven origin"] = f.strokes
    f = starting()
    f.set(MORE_HOME=True)
    f.tick(10)
    f.set(MORE_SEAT=False, RUN_OK=False, SEAT_REQ=False)
    f.tick()
    require(not f.drive and lib.state() == 0, "terminal simultaneous disarm")
    cases["terminal limit and supervisor disarm together"] = f.strokes
    for name, patch in [
        ("both requests", {"SEAT_REQ": True, "HOME_REQ": True}),
        ("already seated", {"MORE_SEAT": False, "MORE_HOME": True, "SEAT_REQ": True}),
        ("ambiguous transit", {"MORE_HOME": True, "SEAT_REQ": True}),
    ]:
        f = ready()
        f.set(**patch)
        f.tick(200)
        require(not f.strokes, name)
        cases[name] = f.strokes
    f = starting()
    f.reset()
    f.tick(31000)
    require(not f.drive and lib.state() == 0, "reset while held")
    cases["logic reset while requested"] = f.strokes
    f = starting()
    f.tick(11000, cpu=False)
    require(not f.drive, "hardware cutoff")
    f.tick(60000, cpu=False)
    require(len(f.strokes) == 2, "stuck high restarted")
    cases["MCU frozen ACTIVE; fixed hardware timer; held request"] = f.strokes
    return cases


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    board = Circuit()
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "shim.c").write_text(
            '#include "stroke.h"\nstatic struct stroke s;\nvoid reset(uint32_t n){stroke_init(&s,n);}\nuint32_t tick(uint32_t n,uint32_t p){return stroke_tick(&s,n,p);}\nint state(void){return s.state;}\n'
        )
        subprocess.run(
            [
                "cc",
                "-std=c11",
                "-Wall",
                "-Werror",
                "-shared",
                "-fPIC",
                "-O2",
                "-I",
                str(P),
                str(P / "stroke.c"),
                str(d / "shim.c"),
                "-o",
                str(d / "sim.so"),
            ],
            check=True,
        )
        cases = exercise(ctypes.CDLL(str(d / "sim.so")), board)
    erc = json.loads((P / "review/erc.json").read_text())
    require(all(not sh["violations"] for sh in erc["sheets"]), "ERC violations")
    safety = dict(
        shunt_nominal_ohm=1.5,
        trip_min_A=0.16 / (1.5 * 1.01),
        trip_typ_A=0.2 / 1.5,
        trip_max_A=0.24 / (1.5 * 0.99),
        theoretical_noload_cycle_s=8 / 0.35 / 220 * 60,
        nominal_oneshot_s=2**21 * 249 / 50 * 1e-6,
        assumed_operating_temp_C=[0, 50],
        software_timeout_ms=9500,
        departure_timeout_ms=1500,
        cooldown_ms=30000,
    )
    tol = 0.001 + 25 * 25e-6
    safety.update(
        hardware_min_s=safety["nominal_oneshot_s"] * (1 - tol) * 0.977,
        hardware_max_s=safety["nominal_oneshot_s"] * (1 + tol) * 1.023,
    )
    files = [
        "circuit.py",
        "draw.py",
        "dock-motor.kicad_sch",
        "connections.csv",
        "parts.csv",
        "stroke.c",
        "stroke.h",
        "pico.c",
        "CMakeLists.txt",
        "check.py",
        "chop.py",
        "review/Dock-motor-rp2040.bin",
        "review/wiring.xml",
        "review/wiring.pdf",
        "review/erc.json",
    ]
    result = {
        "passed": True,
        "scope": "Compiled production state machine and KiCad package-pin digital twin. No energized hardware, force, current waveforms or contact travel measured. Nominal hardware timer; separate tolerance calculation.",
        "cases_time_ms_direction": cases,
        "cases": len(cases),
        "checks": safety,
        "standstill_current_model": sweep(),
        "sha256": {name: digest(P / name) for name in files},
    }
    if args.write:
        (P / "review/verification.json").write_text(json.dumps(result, indent=2) + "\n")
    print(
        f"{len(cases)} cases passed; {safety['trip_max_A']:.4f} A maximum nominal-threshold corner; {safety['hardware_min_s']:.3f}..{safety['hardware_max_s']:.3f} s hardware window"
    )


if __name__ == "__main__":
    main()
