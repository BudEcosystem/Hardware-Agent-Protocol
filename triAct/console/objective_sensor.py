"""Serve the independent objective reader over a same-host BHMS socket."""

import argparse
import asyncio
from importlib import import_module
import json
import os
from pathlib import Path
import re
import secrets
import select
import time

from bhms.server import DeviceFault, DeviceServer
from bhms.server.decorators import Range, Schema
from triAct.firmware.link import SerialPort

proof = import_module("triAct.design.objective-reader.endpoint.proof")
DEVICE = "objective-reader"
HEX = re.compile("[0-9a-f]{16}")
TTL_NS = 1_200_000_000


def host_boot():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def source(fd, uid):
    if os.ttyname(fd).startswith("/dev/pts/"):
        return "fixture"
    dev = os.fstat(fd).st_rdev
    node = Path(f"/sys/dev/char/{os.major(dev)}:{os.minor(dev)}/device").resolve(
        strict=True
    )
    for parent in (node, *node.parents):
        if (parent / "idVendor").exists():
            descriptor = [
                (parent / k).read_text().strip().lower()
                for k in ("idVendor", "idProduct", "serial")
            ]
            if descriptor == ["2e8a", "0005", uid]:
                return "hardware-usb"
            break
    raise ValueError(
        "USB descriptor differs from the commissioned RP2 MicroPython board"
    )


def decode(row):
    """Re-evaluate the raw optical ADC phases independently of firmware's conclusion."""
    monitor_reports_continuity = row.get("continuity_epoch", -1) >= 0
    dep, why = proof.read_bits(
        row["departure"], reject_clipping=monitor_reports_continuity
    )
    if dep is None or dep[-1] != 0:
        raise ValueError(f"Missing electrically witnessed objective departure ({why})")
    if monitor_reports_continuity:
        for frame in row["raw"]:
            word, why = proof.read_bits(frame, reject_clipping=True)
            if word is None:
                raise ValueError(f"Invalid seated-objective receiver burst ({why})")
    objective, why = proof.stable(row["raw"])
    if objective is None or objective != row["objective"]:
        raise ValueError(
            f"Objective code, stable radial registration or seat depth refused ({why})"
        )
    return objective


def _stable_bits(row):
    frames = row.get("raw")
    if not isinstance(frames, (list, tuple)) or len(frames) != 3:
        return [], "three fresh bursts required"
    words = []
    for frame in frames:
        word, reason = proof.read_bits(frame, reject_clipping=True)
        if word is None:
            return [], reason
        words.append(word)
    bits = words[0]
    if not all(w == bits for w in words):
        return [], "optical word changed during exposure"
    epoch = row.get("continuity_epoch")
    if type(epoch) is not int or not 0 <= epoch < 0xFFFFFFFF:
        return bits, "continuity generation unavailable or exhausted"
    return bits, None


def motion_state(row):
    """Interpret raw OQ1 data without deriving a station or direction from motor pulses."""
    bits, fault = _stable_bits(row)
    if fault:
        return "invalid", bits, fault
    release, reason = proof.read_bits(row.get("departure"), reject_clipping=True)
    if not row.get("seat_epoch") or release is None or release[4] != 0:
        return "invalid", bits, "missing electrically valid departure: " + reason
    if bits[4] == 0:
        if row.get("objective") is not None or row["departure"] != row["raw"][-1]:
            return "invalid", bits, "released-depth burst disagrees with monitor"
        return "transit", bits, "three stable released-depth bursts"
    try:
        decode(row)
    except ValueError as exc:
        return "invalid", bits, str(exc)
    return "seated", bits, "three stable registered-depth and identity bursts"


def startup_state(row):
    """Diagnose the current optical word even when a cold monitor has no departure."""
    bits, fault = _stable_bits(row)
    if fault:
        return "invalid", bits, fault, None
    reported = row["reported_objective"]
    epoch = row["seat_epoch"]
    if epoch == 0 and (row["departure"] is not None or reported is not None):
        return (
            "invalid",
            bits,
            "cold monitor reports unearned release or identity",
            None,
        )
    if bits[4] == 0:
        if reported is not None or (epoch > 0 and row["departure"] != row["raw"][-1]):
            return "invalid", bits, "released-depth burst disagrees with monitor", None
        return "transit", bits, "three stable released-depth bursts", None
    if bits[3] != 1 or sum(bits[:3]) != 1:
        return "invalid", bits, "registration, depth or one-hot mismatch", None
    candidate = proof.IDS[bits[:3].index(1)]
    if reported is not None:
        release, _ = proof.read_bits(row["departure"], reject_clipping=True)
        if reported != candidate or release is None or release[4] != 0:
            return (
                "invalid",
                bits,
                "reader conclusion disagrees with optical history",
                None,
            )
    return (
        "candidate",
        bits,
        "stable identity and depth pending fresh departure",
        candidate,
    )


class Reader:
    def __init__(self, path, uid):
        if not HEX.fullmatch(uid):
            raise ValueError("Expected 16-hex reader board UID")
        self.uid = uid
        self.epoch = secrets.token_hex(16)
        self.serial = SerialPort(path, timeout=1.2)
        try:
            self.source = source(self.serial.fd, uid)
        except BaseException:
            self.serial.close()
            raise

    def sample(self, nonce, *, mode="seated"):
        if mode not in ("seated", "motion", "startup"):
            raise ValueError("Unknown objective-reader acquisition mode")
        if not isinstance(nonce, str) or not HEX.fullmatch(nonce):
            raise ValueError("Expected a fresh 16-hex challenge")
        with self.serial.lock:
            fd = self.serial.fd
            start = time.monotonic_ns()
            data = f"OQ1 {nonce}\n".encode()
            if os.write(fd, data) != len(data):
                raise OSError("Incomplete objective-reader challenge")
            line = bytearray()
            while time.monotonic_ns() - start < TTL_NS and len(line) < 8192:
                if b"\n" not in line:
                    remaining = (TTL_NS - time.monotonic_ns() + start) / 1e9
                    if not select.select([fd], [], [], max(0, remaining))[0]:
                        break
                    chunk = os.read(fd, 8192 - len(line))
                    if not chunk:
                        raise OSError("Objective reader disconnected")
                    line.extend(chunk)
                    continue
                raw, line = line.split(b"\n", 1)
                row = json.loads(raw)
                if not isinstance(row, dict) or row.get("nonce") != nonce:
                    continue
                end = time.monotonic_ns()
                if (
                    row.get("v") != "OR1"
                    or row.get("uid") != self.uid
                    or not HEX.fullmatch(str(row.get("boot")))
                    or not int(row["boot"], 16)
                    or type(row.get("seq")) is not int
                    or not 0 < row["seq"] <= 0xFFFFFFFF
                    or type(row.get("seat_epoch")) is not int
                    or not (1 if mode == "seated" else 0)
                    <= row["seat_epoch"]
                    <= 0xFFFFFFFF
                    or (
                        "continuity_epoch" in row
                        and (
                            type(row["continuity_epoch"]) is not int
                            or not 0 <= row["continuity_epoch"] <= 0xFFFFFFFF
                        )
                    )
                ):
                    raise ValueError("Objective-reader identity or epochs disagree")
                if (
                    type(row.get("ms")) is not int
                    or not 30 <= row["ms"] <= 1000
                    or not row["ms"] * 1_000_000 - 2_000_000 <= end - start <= TTL_NS
                ):
                    raise TimeoutError("Expired or inconsistent acquisition clocks")
                if mode == "seated":
                    decode(row)
                elif "objective" not in row or row["objective"] not in (
                    *proof.IDS,
                    None,
                ):
                    raise ValueError("Invalid objective-reader report")
                result = {
                    **{
                        k: row[k]
                        for k in (
                            "uid",
                            "boot",
                            "seq",
                            "seat_epoch",
                            "ms",
                            "departure",
                            "raw",
                        )
                    },
                    "objective": row["objective"],
                    "continuity_epoch": row.get("continuity_epoch", -1),
                    "challenge": nonce,
                    "service_epoch": self.epoch,
                    "host_boot": host_boot(),
                    "source": self.source,
                    "issued_ns": start,
                    "received_ns": end,
                }
                if mode == "motion":
                    state, bits, detail = motion_state(result)
                    result.update(state=state, bits=bits, detail=detail)
                elif mode == "startup":
                    result.update(reported_objective=row["objective"], objective=None)
                    state, bits, detail, candidate = startup_state(result)
                    result.update(
                        state=state,
                        bits=bits,
                        detail=detail,
                        candidate_objective=candidate,
                    )
                return result
            raise TimeoutError("No fresh matched objective-reader sample")


def array(schema, count):
    return {"type": "array", "minItems": count, "maxItems": count, "items": schema}


burst = array(
    array({"type": "integer", "minimum": 0, "maximum": 1023, "x-bhms-unit": "1"}, 6), 7
)
count = Range(1, 0xFFFFFFFF, integer=True, unit="1")
stamp = Range(0, None, integer=True, unit="ns")
RESULT = {
    "uid": str,
    "boot": str,
    "seq": count,
    "seat_epoch": count,
    "continuity_epoch": Range(-1, 0xFFFFFFFF, integer=True, unit="1"),
    "ms": Range(30, 1000, integer=True, unit="ms"),
    "departure": Schema(burst),
    "raw": Schema(array(burst, 3)),
    "objective": str,
    "challenge": str,
    "service_epoch": str,
    "host_boot": str,
    "source": str,
    "issued_ns": stamp,
    "received_ns": stamp,
}


MOTION_RESULT = {
    **RESULT,
    "objective": Schema({"enum": [*proof.IDS, None]}),
    "seat_epoch": Range(0, 0xFFFFFFFF, integer=True, unit="1"),
    "departure": Schema({"anyOf": [burst, {"type": "null"}]}),
    "state": Schema({"enum": ["transit", "seated", "invalid"]}),
    "bits": Schema(
        {
            "type": "array",
            "maxItems": 5,
            "items": {
                "type": "integer",
                "minimum": 0,
                "maximum": 1,
                "x-bhms-unit": "1",
            },
        }
    ),
    "detail": str,
}

STARTUP_RESULT = {
    **MOTION_RESULT,
    "objective": Schema({"type": "null"}),
    "reported_objective": MOTION_RESULT["objective"],
    "candidate_objective": MOTION_RESULT["objective"],
    "state": Schema({"enum": ["candidate", "transit", "invalid"]}),
}


def build_server(reader, state_dir):
    server = DeviceServer(
        "triact-objective-sensor",
        state_dir=Path(state_dir) / reader.uid,
        strict=True,
        programs=False,
    )
    device = server.device(
        DEVICE,
        name="Independent seated objective reader",
        identity={"model": "OR1", "serialNumber": reader.uid},
        capabilities=["triact.optical-objective-witness"],
    )

    @device.property(schema=str, evidence="reported")
    def transport_source():
        return reader.source

    @device.property(schema=str, evidence="reported")
    def service_epoch():
        return reader.epoch

    @device.action(
        effect="none",
        idempotency="relative",
        completion_evidence="reported",
        output=RESULT,
        max_duration_ms=1600,
    )
    async def observe(ctx, challenge: str):
        """Challenge five strobes and report the released seat and three new seated identity bursts."""
        try:
            return await asyncio.to_thread(reader.sample, challenge)
        except (ValueError, KeyError, IndexError, TypeError, OSError) as exc:
            raise DeviceFault(
                str(exc), effect="none", proof="Read-only optical interrogation"
            ) from exc

    async def diagnose(challenge, mode):
        try:
            return await asyncio.to_thread(reader.sample, challenge, mode=mode)
        except TimeoutError as exc:
            raise DeviceFault(
                str(exc),
                code="DEADLINE_EXCEEDED",
                effect="none",
                proof="Read-only optical interrogation",
            ) from exc
        except OSError as exc:
            raise DeviceFault(
                str(exc),
                code="DEVICE_UNAVAILABLE",
                effect="none",
                proof="Read-only optical interrogation",
            ) from exc
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise DeviceFault(
                str(exc), effect="none", proof="Read-only optical interrogation"
            ) from exc

    @device.action(
        effect="none",
        idempotency="relative",
        completion_evidence="reported",
        output=MOTION_RESULT,
        max_duration_ms=1600,
    )
    async def observe_motion(ctx, challenge: str):
        """Sample three fresh strobe bursts and check motion-time optical custody."""
        return await diagnose(challenge, "motion")

    @device.action(
        effect="none",
        idempotency="relative",
        completion_evidence="reported",
        output=STARTUP_RESULT,
        max_duration_ms=1600,
    )
    async def startup(ctx, challenge: str):
        """Diagnose a candidate or released depth for a bounded cold-start requalification."""
        return await diagnose(challenge, "startup")

    return server


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--tty", required=True)
    cli.add_argument("--uid", required=True)
    cli.add_argument("--transport", required=True, help="Same-host unix:/path socket")
    cli.add_argument("--state-dir", type=Path, required=True)
    args = cli.parse_args()
    if not args.transport.startswith("unix:"):
        cli.error("Supply a local Unix socket")
    reader = Reader(args.tty, args.uid)
    try:
        build_server(reader, args.state_dir).run(args.transport)
    finally:
        reader.serial.close()


if __name__ == "__main__":
    main()
