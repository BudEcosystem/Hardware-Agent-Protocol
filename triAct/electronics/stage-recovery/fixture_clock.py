"""Force Linux preemption inside actual native bridge requests and check both time domains."""

from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from triAct.rotor_reader.reader import sample_window, WitnessError


def check():
    directory = HERE.parents[1] / "rotor_reader/bridge"
    subprocess.run(["make", "-s", "-C", directory, "native"], check=True)
    exe = directory / "build/rotor-bridge-native"
    with TemporaryDirectory() as td:
        fifo = Path(td) / "state"
        os.mkfifo(fifo)
        proc = subprocess.Popen(
            [exe, "--state", fifo],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        try:

            def call(seq, hold_ms):
                sent = time.monotonic_ns()
                print(f"RR1 {seq:032x}", file=proc.stdin, flush=True)
                # begin() opens the FIFO after recording the burst start and
                # modeled-clock baseline. Its blocking read holds the exact point.
                with fifo.open("w") as gate:
                    os.kill(proc.pid, signal.SIGSTOP)
                    _, state = os.waitpid(proc.pid, os.WUNTRACED)
                    assert os.WIFSTOPPED(state)
                    try:
                        print("123 234 39 39", file=gate, flush=True)
                        time.sleep(hold_ms / 1000)
                    finally:
                        os.kill(proc.pid, signal.SIGCONT)
                raw = json.loads(proc.stdout.readline())
                rtt = (time.monotonic_ns() - sent) / 1e6
                assert raw["sequence"] == seq
                return raw, rtt

            clean, normal_rtt = call(1, 0)
            interrupted, host_rtt = call(2, 12)
            late, late_rtt = call(3, 95)
            time.sleep(
                0.085
            )  # silence between queries must not count toward the next acquisition
            after, _ = call(4, 0)
            last = 0
            for item, rtt in [
                (clean, normal_rtt),
                (interrupted, host_rtt),
                (after, None),
            ]:
                a, b = sample_window(item["samples"])
                ticks = [s["at_us"] for s in item["samples"]]
                assert a > last and b - a == 10100
                assert all(y - x == 20 for x, y in zip(ticks[::2], ticks[1::2]))
                assert rtt is None or (b - a) / 1000 <= rtt
                last = b
            assert (
                late.get("error") == {"code": "capture-deadline"}
                and "samples" not in late
            )
            rejected = []
            for label, at in [("short", 1), ("long", 30000)]:
                samples = [dict(s) for s in after["samples"]]
                samples[2]["at_us"] = samples[0]["at_us"] + at
                try:
                    sample_window(samples)
                except WitnessError:
                    rejected.append(label)
                else:
                    raise AssertionError("Invalid conversion timing passed")
            return dict(
                evidence="native fixture only",
                raw_pair_skew_us=20,
                burst_sample_span_us=10100,
                interrupted_host_rtt_ms=round(host_rtt, 3),
                late_host_rtt_ms=round(late_rtt, 3),
                real_80ms_deadline_rejected=late["error"]["code"],
                invalid_timing_rejected=rejected,
                queries_strictly_increasing_across_timeout_and_idle=True,
                native_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),
                source_sha256=hashlib.sha256(
                    (directory / "native.c").read_bytes()
                ).hexdigest(),
            )
        finally:
            proc.stdin.close()
            proc.stdout.close()
            proc.terminate()
            proc.wait(timeout=2)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    report = json.dumps(check(), indent=2) + "\n"
    if a.out:
        a.out.write_text(report)
    else:
        print(report, end="")
