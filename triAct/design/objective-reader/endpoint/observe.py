"""Run one fresh USB challenge and compare the physical answer with the requested lens."""

import argparse, json, secrets, time
from proof import stable, read_bits


def check(reply, nonce, elapsed, expected):
    if (
        not isinstance(reply.get("uid"), str)
        or len(reply["uid"]) != 16
        or any(c not in "0123456789abcdef" for c in reply["uid"])
        or type(reply.get("seat_epoch")) != int
        or not 1 <= reply["seat_epoch"] <= 0xFFFFFFFF
        or reply.get("v") != "OR1"
        or reply.get("nonce") != nonce
        or elapsed > 1.2
        or not isinstance(reply.get("boot"), str)
        or len(reply["boot"]) != 16
        or type(reply.get("seq")) != int
        or reply["seq"] < 1
        or not 30 <= reply.get("ms", 0) <= 1000
    ):
        return False, "missing/late/mismatched reply"
    departure, _ = read_bits(reply.get("departure", []))
    if departure is None or departure[-1] != 0:
        return False, "no challenged departure"
    val, reason = stable(reply.get("raw", []))
    if val is None or val != reply.get("objective"):
        return False, reason if val is None else "inconsistent report"
    if val != expected:
        return False, "wrong objective: " + val
    return True, val


if __name__ == "__main__":
    import serial

    p = argparse.ArgumentParser()
    p.add_argument("port")
    p.add_argument("expected", choices=("4x", "10x", "40x"))
    a = p.parse_args()
    with serial.Serial(a.port, 115200, timeout=0.1) as s:
        s.reset_input_buffer()
        nonce = secrets.token_hex(8)
        start = time.monotonic()
        s.write(("OQ1 " + nonce + "\n").encode())
        s.flush()
        result = (False, "deadline")
        line = bytearray()
        while time.monotonic() - start < 1.2 and len(line) < 32000:
            chunk = s.read_until(b"\n", 32000 - len(line))
            line.extend(chunk)
            if not line.endswith(b"\n"):
                continue
            try:
                row = json.loads(line)
                result = check(row, nonce, time.monotonic() - start, a.expected)
                break
            except (ValueError, TypeError, AttributeError):
                line.clear()
        print(json.dumps({"accepted": result[0], "observed_or_reason": result[1]}))
        raise SystemExit(0 if result[0] else 1)
