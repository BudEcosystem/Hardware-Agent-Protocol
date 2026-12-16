"""Drive the OR1 decoder with electrical transients from the five-fork USB reader."""

import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
import hashlib
import importlib.util
import itertools
import json
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ENDPOINT = HERE.parents[1] / "design/objective-reader/endpoint"
spec = importlib.util.spec_from_file_location("objective_proof", ENDPOINT / "proof.py")
proof = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proof)

NORMAL = (0, 1, 0, 1, 1)


def firmware_schedule():
    """Run one real firmware burst against a clocked SPI stub; all times are µs."""
    now = 40.0
    switches = {i: [] for i in range(2, 7)}
    transfers = []
    bit_time = None

    class Pin:
        OUT = 1

        def __init__(self, number, mode=None, value=0):
            self.number = number
            self.level = value

        def value(self, level):
            self.level = level
            if self.number in switches:
                switches[self.number].append((level, now))

    class SPI:
        def __init__(self, bus, *, baudrate, polarity, phase, sck, mosi, miso):
            nonlocal bit_time
            assert (bus, polarity, phase, sck.number, mosi.number, miso.number) == (
                0,
                0,
                0,
                18,
                19,
                16,
            )
            bit_time = 1e6 / baudrate

        def write_readinto(self, sent, received):
            nonlocal now
            assert namespace["cs"].number == 17 and namespace["cs"].level == 0
            assert len(sent) == len(received) == 3 and sent[0] == 1 and sent[2] == 0
            assert (sent[1] & 0x8F) == 0x80
            transfers.append(((sent[1] >> 4) & 7, now))
            now += 8 * len(sent) * bit_time

    def delay(us):
        nonlocal now
        now += us

    class Clock:
        sleep_us = staticmethod(delay)

    # Run only the acquisition definitions. Starting the complete endpoint would
    # also enter its infinite USB polling loop.
    source = ast.parse((ENDPOINT / "main.py").read_text())
    source.body = [
        node
        for node in source.body
        if (
            isinstance(node, ast.FunctionDef) and node.name in {"adc", "phase", "burst"}
        )
        or (
            isinstance(node, ast.Assign)
            and any(
                isinstance(t, ast.Name) and t.id in {"spi", "cs", "strobes"}
                for t in node.targets
            )
        )
    ]
    namespace = {"Pin": Pin, "SPI": SPI, "time": Clock}
    exec(compile(source, str(ENDPOINT / "main.py"), "exec"), namespace)
    rows = namespace["burst"]()
    assert len(rows) == 7 and all(len(row) == 6 for row in rows)
    assert [ch for ch, _ in transfers] == [
        ch for _ in rows for ch in range(6) for _ in range(2)
    ]
    strobes = []
    for history in switches.values():
        assert [level for level, _ in history] == [1, 0]
        strobes.append([t for _, t in history])
    return bit_time, transfers, strobes, now


@dataclass
class Trial:
    name: str
    bits: tuple = NORMAL
    expected: str | None = "10x"
    supply: float = 3.3
    vf: float = 1.10
    shunt: float = 27
    ru: float = 100000
    rd: float = 215000
    gain: float = 0.03
    life_us: float = 30
    wire_ohm: float = 1
    cable_pf: int = 100
    leakage_ua: float = 0
    start_charge: str = "retained"
    changed: dict = field(default_factory=dict)
    ties: dict = field(default_factory=dict)


def pulses(name, intervals):
    points = ["0 0"]
    for a, b in intervals:
        points += [
            f"{a:.4f}u 0",
            f"{a + 0.04:.4f}u 3.3",
            f"{b - 0.04:.4f}u 3.3",
            f"{b:.4f}u 0",
        ]
    return f"V{name} {name} 0 PWL(" + " ".join(points) + ")"


def deck(trial, schedule):
    bit_us, transactions, strobes, end = schedule
    text = [
        "TriAct objective witness instrument",
        (HERE / "fork.cir").read_text(),
        f"Vref vdd 0 {trial.supply}",
        f"Rshunt shunt 0 {trial.shunt}",
        "Rshiso shunt ch5 1k",
        "Csh ch5 0 1n",
        "Csample hold 0 20p",
        "Rhold hold 0 10T",
        ".model MUX SW(Ron=1000 Roff=1e12 Vt=1.5 Vh=.1)",
    ]
    cleanup = []
    measure = []
    for channel in range(6):
        intervals = []
        for k, (selected, start) in enumerate(transactions):
            if selected != channel:
                continue
            # After the start bit of 01h, single-ended bit and channel
            # address, model a 1.5-clock aperture on the second SPI byte.
            t = start + 11.5 * bit_us
            close = t + 1.5 * bit_us
            intervals.append((t, close))
            cleanup.append((t - 5, t - 1))
            if k % 2:
                measure.append(
                    f".meas tran r{k // 12}c{channel} FIND v(hold) AT={close - 0.08:.4f}u"
                )
        text += [
            pulses(f"mux{channel}", intervals),
            f"Smux{channel} ch{channel} hold mux{channel} 0 MUX",
            f"Cpin{channel} ch{channel} 0 7p",
            f"Ileak{channel} ch{channel} 0 {trial.leakage_ua}u",
        ]
    if trial.start_charge != "retained":
        rail = {"zero": "0", "full": "vdd"}[trial.start_charge]
        text += [
            pulses("reset", sorted(cleanup)),
            f"Sreset hold {rail} reset 0 RESET",
            ".model RESET SW(Ron=5 Roff=1e12 Vt=1.5 Vh=.1)",
        ]
    for i, bit in enumerate(trial.bits):
        param = dict(
            vf=trial.vf,
            ru=trial.ru,
            rd=trial.rd,
            gain=(trial.gain if bit else 0.00002),
            wire=trial.wire_ohm,
            cwire=f"{trial.cable_pf}p",
            lifetime=f"{trial.life_us}u",
        )
        param.update(trial.changed.get(i, {}))
        text.append(pulses(f"cmd{i}", [strobes[i]]))
        extra = "0"
        if i in trial.ties:
            other = trial.ties[i]
            extra = f"extra{i}"
            text.append(f"Bextra{i} {extra} 0 V=v(cmd{other})*.00003")
        settings = " ".join(f"{k}={v}" for k, v in param.items())
        text.append(f"Xfork{i} vdd cmd{i} shunt ch{i} {extra} FORK {settings}")
    return "\n".join(
        [
            *text,
            ".options method=gear reltol=0.0003",
            f".tran 4u {end + 10}u",
            *measure,
            ".end",
            "",
        ]
    )


def simulate(trial, binary, temp, schedule):
    path = temp / (trial.name + ".cir")
    path.write_text(deck(trial, schedule))
    out = subprocess.run(
        [binary, "-b", str(path)], capture_output=True, text=True, check=True
    )
    values = {
        (int(r), int(c)): float(v)
        for r, c, v in re.findall(r"^r(\d)c(\d)\s*=\s*([-+\d.eE]+)", out.stdout, re.M)
    }
    if len(values) != 42:
        raise RuntimeError(
            f"{trial.name} returned {len(values)} conversions: {out.stderr[-800:]}"
        )
    raw = [
        [min(1023, max(0, int(1024 * values[r, c] / trial.supply))) for c in range(6)]
        for r in range(7)
    ]
    # The current monitor checks for rail clipping before arming or reporting a seat.
    bits, reason = proof.read_bits(raw, reject_clipping=True)
    value = None
    if bits is not None:
        value, reason = proof.decode(raw)
    if value != trial.expected:
        raise ValueError(
            f"{trial.name} decoded {value} ({reason}), expected {trial.expected}: {raw}"
        )
    return dict(trial=asdict(trial), raw=raw, decoded=value, reason=reason)


def trials():
    rows = []
    for bits in itertools.product((0, 1), repeat=5):
        expected = (
            proof.IDS[bits.index(1)]
            if bits[3:] == (1, 1) and sum(bits[:3]) == 1
            else None
        )
        rows.append(Trial("word-" + "".join(map(str, bits)), bits, expected))
    for charge in ("zero", "full"):
        for name, v, vf, ru, rd, shunt, leak in [
            ("weak", 3.0, 1.30, 99000, 217150, 26.73, 1),
            ("strong", 3.6, 1.05, 101000, 212850, 27.27, -1),
        ]:
            rows.append(
                Trial(
                    name + "-" + charge,
                    supply=v,
                    vf=vf,
                    ru=ru,
                    rd=rd,
                    shunt=shunt,
                    leakage_ua=leak,
                    start_charge=charge,
                    life_us=100,
                    wire_ohm=2,
                    cable_pf=300,
                )
            )
    for i in range(5):
        for label, p in [
            ("receiver-open", dict(leadopen=1e12)),
            ("receiver-shorted", dict(collectorgnd=0.1)),
            ("eol-open", dict(rd=1e12)),
            ("led-shorted", dict(shortled=1)),
            ("led-open", dict(led=1e12)),
        ]:
            rows.append(Trial(f"{label}-{i}", expected=None, changed={i: p}))
    rows += [
        Trial("loaded-recovery-400us-low-gain", life_us=400, gain=0.03),
        Trial("loaded-recovery-400us-high-gain", expected=None, life_us=400, gain=0.30),
        Trial("loaded-recovery-600us-high-gain", expected=None, life_us=600, gain=0.30),
        Trial("partial-mask", expected=None, changed={1: dict(gain=0.002)}),
        Trial("optical-crosstalk", expected=None, ties={0: 1}),
        Trial("slow-recovery", expected=None, life_us=4500),
        Trial("excess-ambient", expected=None, changed={4: dict(ambient="8u")}),
        # A full four-wire transposition is electrically consistent; commissioning has to detect it.
        Trial("transposed-4x-10x", bits=(1, 0, 0, 1, 1), expected="4x"),
    ]
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ngspice", default="ngspice")
    args = ap.parse_args()
    schedule = firmware_schedule()
    with (
        tempfile.TemporaryDirectory() as work,
        ThreadPoolExecutor(max_workers=4) as pool,
    ):
        result = list(
            pool.map(
                lambda c: simulate(c, args.ngspice, Path(work), schedule), trials()
            )
        )
    h = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    (HERE / "review" / "signal-response.json").write_text(
        json.dumps(
            dict(
                firmware_sha256=h(ENDPOINT / "main.py"),
                decoder_sha256=h(ENDPOINT / "proof.py"),
                circuit_sha256=h(HERE / "fork.cir"),
                algorithm_sha256=h(Path(__file__)),
                cases=len(result),
                spi_baud=round(1e6 / schedule[0]),
                transfer_count_per_burst=len(schedule[1]),
                strobe_intervals_us=schedule[2],
                units="ADC counts from ngspice volts; ideal unipolar 10-bit converter",
                trials=result,
            ),
            indent=2,
        )
        + "\n"
    )
    print(
        f"{len(result)} complete seven-phase bursts; {42 * len(result)} retained conversions checked against the firmware decoder."
    )


if __name__ == "__main__":
    main()
