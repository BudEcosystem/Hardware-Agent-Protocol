"""Exercise archived ARM code with pin straps and protocol frames. Uses no serial hardware."""

import argparse
from binascii import crc_hqx
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys

from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R3,
    UC_ARM_REG_R4,
    UC_ARM_REG_R5,
    UC_ARM_REG_SP,
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from triAct.firmware.link import Mode, Op, Reply, Request, Status

FW = ROOT / "triAct/firmware"
RAM = 0x20000000
SP = RAM + 0x19000
HALT = RAM + 0x1A000
GPIOB = 0x50000400
REGS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)


class Arm:
    def __init__(self, path):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        self.cpu.mem_map(RAM, 0x42000)
        self.cpu.mem_map(0x50000000, 0x10000)
        self.cpu.mem_map(0x08000000 if "G031" in path.name else 0x10000000, 0x20000)
        with path.open("rb") as stream:
            elf = ELFFile(stream)
            self.syms = {
                s.name: s["st_value"]
                for s in elf.get_section_by_name(".symtab").iter_symbols()
            }
            for seg in elf.iter_segments():
                if seg["p_type"] == "PT_LOAD" and seg["p_filesz"]:
                    self.cpu.mem_write(seg["p_vaddr"], seg.data())

    def call(self, name, args, tail=()):
        self.cpu.reg_write(UC_ARM_REG_SP, SP)
        self.cpu.reg_write(UC_ARM_REG_LR, HALT | 1)
        self.cpu.mem_write(SP, bytes(128))
        if tail:
            self.cpu.mem_write(SP, struct.pack("<" + "I" * len(tail), *tail))
        for r, v in zip(REGS, args):
            self.cpu.reg_write(r, v)
        self.run(self.syms[name], HALT)
        return self.cpu.reg_read(UC_ARM_REG_R0)

    def run(self, start, end):
        self.cpu.emu_start(start | 1, end & ~1, count=100000)
        if self.cpu.reg_read(UC_ARM_REG_PC) != end & ~1:
            raise RuntimeError("ARM routine did not reach its return point")


def pod_case(path, strapped, objdump):
    a = Arm(path)
    asm = subprocess.check_output(
        [objdump, "-d", "--disassemble=main", path], text=True
    )
    # The archived images call pod_init, test the actual GPIOB IDR, then
    # apply_outputs. Execute that exact block with the documented silicon pins.
    m = re.search(r"^\s*[0-9a-f]+:.*<pod_init>\n\s*([0-9a-f]+):", asm, re.M)
    if not m:
        raise ValueError("Expected linked startup pod_init call")
    state = a.syms["pod"]
    a.call("pod_init", (state, 5))
    a.cpu.reg_write(UC_ARM_REG_R4, GPIOB)
    a.cpu.reg_write(UC_ARM_REG_R5, state)
    a.cpu.mem_write(GPIOB + 16, struct.pack("<I", strapped))
    a.run(int(m[1], 16), a.syms["apply_outputs"])
    req, out, uid = RAM + 0x8000, RAM + 0x8100, RAM + 0x8200
    a.cpu.mem_write(uid, struct.pack("<III", 1, 2, 3))
    a.cpu.mem_write(req, struct.pack("<B3xIIIiii", Op.READ, 0, 0, 7, 84, 0, 0))
    # The legacy ARM ABI has a shorter by-value input structure. Extra stack
    # space is ignored. Put the same valid UID address in either layout.
    a.call("pod_reply", (out, state, req, Status.OK), (10, 0, 0, 0, uid, 0, uid))
    reply = Reply.decode(bytes(a.cpu.mem_read(out, 64)))
    assert reply.echo == 7 and reply.request_tag == int.from_bytes(
        Request(Op.READ, sequence=7, a=84).encode()[30:], "little"
    )
    assert not reply.permit
    return {
        "mode": reply.mode.name,
        "fault": reply.fault,
        "revision": reply.stage_recovery_revision,
        "limit_ms": reply.probe_engage_ms,
    }


def hub_case(path):
    a = Arm(path)
    # Pico SDK dispatches these two C library calls to the chip's mask ROM.
    for name in ("__wrap_memset", "__wrap_memcpy"):

        def rom(uc, pc, size, operation):
            dst, val, n = [uc.reg_read(r) for r in REGS[:3]]
            contents = (
                bytes([val & 255]) * n
                if operation == "__wrap_memset"
                else bytes(uc.mem_read(val, n))
            )
            uc.mem_write(dst, contents)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        addr = a.syms[name] & ~1
        a.cpu.hook_add(UC_HOOK_CODE, rom, name, addr, addr)
    state, out, noop = RAM + 0x8000, RAM + 0x9000, RAM + 0x10000
    a.cpu.mem_write(
        noop, b"\x70\x47"
    )  # bx lr, only the physical relay write is stubbed
    a.call("hub_init", (state, 0, noop | 1, 0), (456, 0))
    request = struct.pack("<2sBBB3xQI32s", b"TH", 1, 1, 0, 0, 0x87654321, bytes(32))
    request += struct.pack("<H", crc_hqx(request, 0xFFFF))
    for i, b in enumerate(request):
        got = a.call("hub_byte", (state, b, 0xFF, 0), (1, 9, out))
        assert got == (i == len(request) - 1)
    packet = bytes(a.cpu.mem_read(out, 102))
    assert packet[:6] == b"TS\x01\x01\0\0" and packet[20] == 0
    assert int.from_bytes(packet[30:32], "little") == crc_hqx(request[:-2], 0xFFFF)
    assert int.from_bytes(packet[-2:], "little") == crc_hqx(packet[:-2], 0xFFFF)
    return {
        "revision": packet[35] if packet[32:35] == b"SRH" else None,
        "active_port": packet[20],
    }


def check(objdump):
    report = {
        "scope": "Archived ARM instruction execution for boot strap branch, READ 84 and carrier INFO; injected GPIO values and no physical hardware.",
        "pod": {},
        "carrier": {},
        "sha256": {},
    }
    for variant, group, image in [
        ("phase legacy", "", "TriAct-G031K8"),
        ("guarded original", "", "TriAct-G031K8-clutch"),
        ("stage recovery", "rotor-recovery", "TriAct-G031K8-clutch"),
    ]:
        path = FW / "stm32/review" / group / (image + ".elf")
        rows = {}
        for strap, bits in [
            ("C", 0),
            ("D", 1 << 9),
            ("D failed PB6", (1 << 9) | (1 << 6)),
        ]:
            row = pod_case(path, bits, objdump)
            fitted = strap == ("C" if variant == "phase legacy" else "D")
            assert (row["mode"], row["fault"]) == (
                ("IDLE", 0) if fitted else ("TRIPPED", 9)
            )
            capable = variant == "stage recovery" and fitted
            assert (row["revision"], row["limit_ms"]) == (
                (1, 200) if capable else (None, None)
            )
            rows[strap] = row
        report["pod"][variant] = rows
        report["sha256"][str(path.relative_to(ROOT))] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
    for group, revision in [("", None), ("rotor-recovery", 1)]:
        path = FW / "hub/review" / group / "TriAct-Pico-hub.elf"
        row = hub_case(path)
        assert row["revision"] == revision
        report["carrier"][group or "original"] = row
        report["sha256"][str(path.relative_to(ROOT))] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
    subprocess.run(["make", "-s", "-C", FW, "build/test-pod"], check=True)
    core = FW / "build/test-pod"
    report["native_core_checks"] = subprocess.check_output(
        [core], text=True
    ).splitlines()
    for path in (core, FW / "test_pod.c", FW / "pod.c", FW / "pod.h"):
        report["sha256"][str(path.relative_to(ROOT))] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--objdump", default="arm-none-eabi-objdump")
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    s = json.dumps(check(args.objdump), indent=2) + "\n"
    if args.out:
        args.out.write_text(s)
    else:
        print(s, end="")
