"""Reopen KiCad exports, evaluate the target C on circuit-generated ADC scans and faults."""

import argparse
import ctypes as c
import hashlib
import itertools
import json
import os
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import circuit as hw

os.environ["OPENBLAS_NUM_THREADS"] = "1"
import numpy as np

P = hw.P
N = 10
A = c.c_uint16 * N


class Sample(c.Structure):
    _fields_ = [
        ("dark", A),
        ("active", A * N),
        ("shunt", A),
        ("idle_shunt", c.c_uint16),
        ("force_word", c.c_uint16),
        ("elapsed_us", c.c_uint16),
        ("carrier", c.c_uint16),
        ("readback", c.c_uint16 * 4),
        ("previous_command", c.c_uint8),
        ("force_ack", c.c_bool),
    ]


class Profile(c.Structure):
    _fields_ = [
        ("bright_min", A),
        ("dark_max", A),
        ("force_lo", c.c_uint16),
        ("force_hi", c.c_uint16),
        ("commissioned", c.c_bool),
    ]


class Filter(c.Structure):
    _fields_ = [("previous", c.c_uint8), ("healthy", c.c_bool)]


class Result(c.Structure):
    _fields_ = [("bits", c.c_uint8), ("valid", c.c_bool)]


def rawforce(n):
    return round(16384 * (0.20 + 0.60 * n / 15))


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def adc(v):
    return int(np.clip(round(v / 3.3 * 4095), 0, 4095))


def baseline(i):
    return round(4095 * hw.eol[i] / (10000 + hw.eol[i]))


prof = Profile(
    A(*[350] * 10), A(*[80] * 10), rawforce(6.9) + 1, rawforce(7.6) - 1, True
)


def scan(mask, short=(), broken=()):
    """DC fixture. Ten drive wires, ten receive wires, two separate local returns.
    Ground = ideal housekeeping reference. Far detector return and EOL join at the
    sensor. LED Vf 1.20 V + 12 ohm; white 2.6% CTR, black 0.02%. These are
    deliberately synthetic reflectances for logic and wiring tests.
    """
    # nodes: 0..9 remote A,10..19 remote C,20 LED common; local C when split
    # extra nodes 21..30 for carrier-side divided detector lines.
    aa = np.zeros((35, 35))
    ii = np.zeros(35)

    def resistor(m, i, a, b, ohms):
        y = 1 / ohms
        m[a, a] += y
        if b is not None:
            m[b, b] += y
            m[a, b] -= y
            m[b, a] -= y

    aa += np.eye(35) * 1e-12
    for n in range(2):
        if 31 + n not in broken:
            resistor(aa, ii, 31 + n, None, 0.1)
        if 33 + n not in broken:
            resistor(aa, ii, 33 + n, 20, 0.1)
    resistor(aa, ii, 20, None, 47)
    for j in range(N):
        resistor(aa, ii, 21 + j, None, 10000)
        ii[21 + j] += 0.00033
        resistor(aa, ii, 10 + j, 31 + int(j >= 6), hw.eol[j])
        if (10 + j) not in broken:
            resistor(aa, ii, 10 + j, 21 + j, 1)
        if j not in broken:
            resistor(aa, ii, j, None, 220)
    if short:
        a, b = short
        if b == "V":
            resistor(aa, ii, a, None, 0.02)
            ii[a] += 3.3 / 0.02
        else:
            resistor(aa, ii, a, None if b == "G" else b, 0.02)

    def state(lit):
        m = aa.copy()
        v = ii.copy()
        if lit in range(N) and lit not in broken:
            v[lit] += 3.3 / 220
        active = set()
        for _ in range(8):
            n = m.copy()
            t = v.copy()
            for j in active:
                ret = 33 + int(j >= 6)
                resistor(n, t, j, ret, 12)
                t[j] += 1.2 / 12
                t[ret] -= 1.2 / 12
            voltage = np.linalg.solve(n, t)
            nxt = {
                j
                for j in range(N)
                if voltage[j] - voltage[33 + int(j >= 6)] > 1.2 + 1e-8
            }
            if nxt == active:
                break
            active = nxt
        # Use the same independent electrical source for emitted light + shunt.
        for j in active:
            light = max(0, (voltage[j] - voltage[33 + int(j >= 6)] - 1.2) / 12)
            current = light * (0.026 if mask & (1 << j) else 0.0002)
            t[10 + j] -= current
            t[31 + int(j >= 6)] += current
        voltage = np.linalg.solve(n, t)
        return [adc(x) for x in voltage[21:31]], adc(voltage[20])

    s = Sample()
    d, idle = state(-1)
    s.dark = A(*d)
    s.idle_shunt = idle
    for i in range(N):
        vals, cur = state(i)
        s.active[i] = A(*vals)
        s.shunt[i] = cur
    s.force_word = rawforce(7.2)
    s.force_ack = True
    s.elapsed_us = 4200
    s.carrier = 2048
    return s


def logic(mask):
    b = [bool(mask & (1 << i)) for i in range(N)]
    if b[0] and b[1] or b[2] and b[3] or b[6] and b[7]:
        return (False, 0)
    return (
        True,
        int((b[4] or b[5]) and b[0] and b[2])
        | 2 * int((b[4] or b[5]) and b[1] and b[3])
        | 4 * int((b[8] or b[9]) and b[6])
        | 8 * int((b[8] or b[9]) and b[7]),
    )


def prove(evaluate):
    n_ok = 0
    template = scan(0)
    for mask in range(1024):
        s = Sample.from_buffer_copy(template)
        for i in range(N):
            s.active[i][i] = s.dark[i] - (500 if mask & 1 << i else 5)
        assert evaluate(s) == logic(mask), (mask, evaluate(s), logic(mask))
        n_ok += 1
    # Six independent states with opposite markers, bolts, keys and both families
    # in legitimate transition. A wiring failure must never grant a new endpoint.
    states = [0b0101010101, 0b1010101010, 0b1000010000, 0b0011110101, 0b1001101000, 0]
    shorts = list(itertools.combinations(range(21), 2)) + [
        (i, rail) for i in range(21) for rail in ("G", "V")
    ]
    opened = hard = quiet = 0
    for m in states:
        healthy = scan(m)
        assert evaluate(healthy) == logic(m), (m, evaluate(healthy), logic(m))
        for x in [*range(20), 31, 32, 33, 34]:
            assert not evaluate(scan(m, broken=[x]))[0], (m, x)
            opened += 1
        for pair in shorts:
            good, bits = evaluate(scan(m, short=pair))
            assert not (bits & ~logic(m)[1]), (m, pair, bits)
            if good:
                quiet += 1
            else:
                hard += 1
    # Classifier/clock and final-output injections.
    s = scan(0x155)
    force_checks = 0
    for w in [
        rawforce(6.8),
        rawforce(7.7),
        0,
        16383,
        *[s.force_word | i << 14 for i in (1, 2, 3)],
    ]:
        v = Sample.from_buffer_copy(s)
        v.force_word = w
        assert not evaluate(v)[0]
        force_checks += 1
    v = Sample.from_buffer_copy(s)
    v.force_ack = False
    assert not evaluate(v)[0]
    for attr, num in [
        ("elapsed_us", 0),
        ("elapsed_us", 7501),
        ("idle_shunt", 25),
        ("carrier", 1799),
    ]:
        v = Sample.from_buffer_copy(s)
        setattr(v, attr, num)
        assert not evaluate(v)[0]
    readbacks = 0
    for cmd in range(16):
        v = Sample.from_buffer_copy(s)
        v.previous_command = cmd
        for i in range(4):
            v.readback[i] = 1950 if cmd >> i & 1 else 0
        assert evaluate(v)[0]
        for i in range(4):
            for val in [1024, 0 if cmd >> i & 1 else 1900]:
                x = Sample.from_buffer_copy(v)
                x.readback[i] = val
                assert not evaluate(x)[0]
                readbacks += 1
    for i in range(10):
        v = Sample.from_buffer_copy(s)
        v.shunt[i] = 0
        assert not evaluate(v)[0]
        v = Sample.from_buffer_copy(s)
        v.active[i][(i + 1) % 10] -= 100
        assert not evaluate(v)[0]
    assert not evaluate(s, Profile())[0]
    return dict(
        optical_state_words=n_ok,
        opened_signal_cases_rejected=opened,
        short_cases_refused=hard,
        short_cases_electrically_latent_without_false_endpoint=quiet,
        output_readback_faults=readbacks,
        high_low_or_diagnostic_force_words_refused=force_checks,
        synthetic_7p2_N_word=s.force_word,
    )


def clipping():
    values = []
    for e in hw.eol:
        base = 4095 * e / (1e4 + e)
        for x, y, delta in itertools.product((0.99, 1.01), (0.99, 1.01), (-20, 20)):
            values.append(abs(4095 * e * x / (e * x + 10000 * y) + delta - base))
    # Output HIGH at conservative 3.15 V field, 0.25 V driver drop; 9.5k
    # carrier pulldown in parallel with the added 2x10k sense divider.
    parallel = 1 / (1 / 9500 + 1 / 19800)
    voh = (3.15 - 0.25) * parallel / (parallel + 333.3)
    return {
        "max_dark_error_counts_resistors_plus_assumed_20_counts": round(max(values), 3),
        "dark_acceptance_counts": 55,
        "minimum_relative_VOH": round(voh / 3.15, 5),
        "TCA9535_VIH_fraction": 0.7,
        "initial_3p3_current_budget_mA_to_measure": 100,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--target", type=Path, required=True)
    a = parser.parse_args()
    report = P / "review"
    net = ET.parse(report / "wiring.xml")
    nw = {}
    for ns in net.findall(".//nets/net"):
        for pin in ns.findall("node"):
            nw[pin.get("ref"), pin.get("pin")] = ns.get("name").lstrip("/")
    for ref, part in hw.PARTS.items():
        for uid, (_, n) in part["pins"].items():
            if n != "-":
                assert nw.get((ref, uid)) == n, (ref, uid, n, nw.get((ref, uid)))
    assert not [
        v
        for sheet in json.loads((report / "erc.json").read_text())["sheets"]
        for v in sheet["violations"]
    ]
    for name in ("head-drc.json", "force-drc.json"):
        drc = json.loads((report / name).read_text())
        assert not drc["violations"] and not drc["unconnected_items"]
    with tempfile.TemporaryDirectory() as d:
        so = Path(d) / "cw.so"
        subprocess.run(
            [
                "cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-shared",
                "-fPIC",
                P / "policy.c",
                "-o",
                so,
            ],
            check=True,
        )
        lib = c.CDLL(str(so))
        f = lib.cw_evaluate
        f.argtypes = [c.POINTER(Sample), c.POINTER(Profile)]
        f.restype = Result

        def assess(s, profile=prof):
            v = f(c.byref(s), c.byref(profile))
            return bool(v.valid), v.bits

        proof = prove(assess)
        ff = lib.cw_publish
        ff.argtypes = [c.POINTER(Filter), Result]
        ff.restype = Result
        h = Filter()
        for good, bits, eg, eb in [
            (1, 5, 0, 0),
            (1, 5, 1, 5),
            (1, 10, 1, 0),
            (1, 10, 1, 10),
            (0, 0, 0, 0),
            (1, 2, 0, 0),
            (1, 2, 1, 2),
        ]:
            ans = ff(c.byref(h), Result(bits, good))
            assert (ans.valid, ans.bits) == (eg, eb)
        proof["promotion_revocation_steps"] = 7
    from threshold import intervals

    rows = [
        {
            "channel": name,
            "fixture_state": state,
            "dark_adc": 1800,
            "lit_adc": 1800 - val,
        }
        for name in hw.channels
        for state, nom in [("endpoint", 500), ("opposite", 10), ("forbidden", 300)]
        for val in (nom, nom + 3)
    ]
    assert all(x["separated"] for x in intervals(rows, 20).values())
    rows[4]["lit_adc"] = 1301
    assert not intervals(rows, 20)[hw.channels[0]]["separated"]
    assert digest(a.target) == digest(report / "Observer-only-rp2040.bin")
    docs = [
        "policy.c",
        "policy.h",
        "profile.h",
        "threshold.py",
        "pico.c",
        "CMakeLists.txt",
        "circuit.py",
        "head.py",
        "draw.py",
        "verify.py",
        "retained-witness.kicad_sch",
        "sensor-head.kicad_pcb",
        "force-head.kicad_pcb",
        "force_head.py",
        "review/force-drc.json",
        "review/force-head-gerbers-drill.zip",
        "review/head-drc.json",
        "review/wiring.xml",
        "review/sensor-head-gerbers-drill.zip",
        "review/Observer-only-rp2040.bin",
    ]
    result = dict(
        model="CW1 passively read cassette; disabled first-article target, calibrated fixture values only",
        pass_checks=True,
        physical_enrolment=False,
        actual_netlist_components=len(net.findall(".//components/comp")),
        erc_violations=0,
        head_drc_violations=0,
        head_unrouted=0,
        classifier=proof,
        bounds=clipping(),
        sha256={x: digest(P / x) for x in docs},
    )
    if a.write:
        (report / "verification.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(proof))


if __name__ == "__main__":
    main()
