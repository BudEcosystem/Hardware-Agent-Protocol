"""Drive the compiled host receiver, including independent sender and receiver stalls."""

import json
import os
from pathlib import Path
import secrets
import signal
import socket
import struct
import subprocess
import tempfile
import time

from hashlib import sha256

DEST = (
    Path(__file__).resolve().parent
    / "generated/post-mount/chd-20/simulation/13000/engaged-stops"
)

SOURCE = Path(__file__).parent / "workcell/fieldbus/chd_command_age.c"
MS = 1_000_000


def wait(t):
    delay = t - time.monotonic_ns()
    if delay > 0:
        time.sleep(delay / 1e9)


def trial(binary, case):
    start = time.monotonic_ns() + 60 * MS
    session = secrets.randbits(63) or 1
    tx, rx = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    with (
        tx,
        rx,
        subprocess.Popen(
            [str(binary), str(rx.fileno()), str(start), str(session)],
            pass_fds=(rx.fileno(),),
            stdout=subprocess.PIPE,
            text=True,
        ) as child,
    ):
        assert child.stdout.readline().strip() == "READY"
        sent = []

        def send(seq, stamp, kind=1, epoch=session):
            tx.send(struct.pack("<4Q", epoch, kind, seq, stamp))
            sent.append(
                dict(
                    sequence=seq,
                    source_ns=stamp,
                    kind=kind,
                    correct_session=epoch == session,
                    sent_ns=time.monotonic_ns(),
                )
            )

        suspended_at = resumed_at = None
        if case == "receiver suspended":
            wait(start + 5 * MS)
            os.kill(child.pid, signal.SIGSTOP)
            _, status = os.waitpid(child.pid, os.WUNTRACED)
            assert os.WIFSTOPPED(status)
            suspended_at = time.monotonic_ns()
            wait(start + 320 * MS)
            os.kill(child.pid, signal.SIGCONT)
            resumed_at = time.monotonic_ns()
        elif case != "sender silent":
            for seq in range(1, 14):
                wait(start + (4 * seq - 2) * MS)
                if case == "valid renewal":
                    send(seq, time.monotonic_ns(), kind=2 if seq == 13 else 1)
                elif seq <= 4:
                    if case == "relay repeats source":
                        send(seq, start)
                    elif case == "mismatched session":
                        send(seq, time.monotonic_ns(), epoch=session ^ 1)
                    elif case == "future source":
                        send(seq, time.monotonic_ns() + 100 * MS)
                else:
                    break
        out, _ = child.communicate(timeout=2)
        assert child.returncode == 0
    receipt = json.loads(out)
    assert receipt["start_ns"] == start
    result = dict(
        case=case,
        sent=sent,
        suspended_at_ns=suspended_at,
        resumed_at_ns=resumed_at,
        **receipt,
        elapsed_ms=(receipt["stop_ns"] - start) / MS,
    )
    if case == "valid renewal":
        assert receipt["cause"] == "stop received" and receipt["accepted"] > 0
    else:
        assert (
            receipt["cause"] == "source expired"
            and receipt["deadline_ns"] == start + 20 * MS
        )
        assert receipt["stop_ns"] >= receipt["deadline_ns"]
    if case == "receiver suspended":
        assert (
            receipt["stop_ns"] >= suspended_at
            and receipt["stop_ns"] >= start + 320 * MS
        )
    if case in ("mismatched session", "future source"):
        assert receipt["accepted"] == 0 and receipt["rejected"] > 0
    if case == "relay repeats source":
        assert receipt["accepted"] > 0
    return result


def run():
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "receiver"
        subprocess.run(
            [
                "cc",
                "-std=c11",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(SOURCE),
                "-o",
                str(binary),
            ],
            check=True,
        )
        rows = [
            trial(binary, case)
            for _ in range(8)
            for case in (
                "valid renewal",
                "sender silent",
                "relay repeats source",
                "mismatched session",
                "future source",
                "receiver suspended",
            )
        ]
        data = dict(
            host=os.uname().machine,
            kernel=os.uname().release,
            source_sha256=sha256(SOURCE.read_bytes()).hexdigest(),
            binary_sha256=sha256(binary.read_bytes()).hexdigest(),
            period_ms=4,
            source_lifetime_ms=20,
            runs=rows,
        )
    (DEST / "host-receiver.json").write_text(json.dumps(data, indent=2) + "\n")
    for case in sorted({r["case"] for r in rows}):
        times = [r["elapsed_ms"] for r in rows if r["case"] == case]
        print(case, min(times), max(times))


if __name__ == "__main__":
    run()
