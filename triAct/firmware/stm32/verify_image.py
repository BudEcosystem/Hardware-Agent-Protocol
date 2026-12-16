"""Verify the actual linked ELF, flat image, journal reservation and current board pin map."""

import csv
import hashlib
import json
import re
from pathlib import Path
import struct
import subprocess
import sys

app = Path(sys.argv[1])
prefix = sys.argv[2]
here = Path(__file__).resolve().parent
elf = app.with_suffix(".elf").read_bytes()
raw = app.with_suffix(".bin").read_bytes()


def require(ok, text):
    if not ok:
        raise ValueError(text)


def digest(data):
    return hashlib.sha256(data).hexdigest()


require(elf[:7] == b"\x7fELF\x01\x01\x01", "Expected little-endian ELF32")
header = struct.unpack_from("<HHIIIIIHHHHHH", elf, 16)
require(header[1] == 40 and header[0] == 2, "Expected ARM executable")
require(len(raw) <= 56 * 1024, "Boot journal overlap")
loads = []
for i in range(header[9]):
    p = struct.unpack_from("<IIIIIIII", elf, header[4] + i * header[8])
    kind, off, va, pa, file_size, mem_size, flags, align = p
    if kind != 1:
        continue
    if file_size:
        require(
            0x08000000 <= pa and pa + file_size <= 0x0800E000,
            "Load would enter journal or wrong flash",
        )
        rel = pa - 0x08000000
        require(
            raw[rel : rel + file_size] == elf[off : off + file_size],
            "ELF/BIN payload mismatch",
        )
    if 0x20000000 <= va < 0x20010000:
        require(va + mem_size <= 0x20002000, "RAM segment overflow")
    loads.append(
        {
            "physical": hex(pa),
            "virtual": hex(va),
            "file_bytes": file_size,
            "memory_bytes": mem_size,
        }
    )
symbols = {}
output = subprocess.check_output(
    [prefix + "nm", "-n", app.with_suffix(".elf")], text=True
)
for row in output.splitlines():
    fields = row.split()
    if len(fields) == 3:
        symbols[fields[2]] = int(fields[0], 16)
require(
    not subprocess.check_output([prefix + "nm", "-u", app.with_suffix(".elf")]).strip(),
    "Undefined symbols",
)
vectors = {
    1: "Reset_Handler",
    2: "NMI_Handler",
    3: "HardFault_Handler",
    15: "SysTick_Handler",
    21: "EXTI0_1_IRQHandler",
    44: "USART2_IRQHandler",
}
for slot, symbol in vectors.items():
    enabled = struct.unpack_from("<I", raw, 4 * slot)[0]
    require(enabled == (symbols[symbol] | 1), "Wrong Thumb vector for " + symbol)
    require(enabled != (symbols["Default_Handler"] | 1), "Vector left at default")
require(
    struct.unpack_from("<I", raw)[0] == symbols["_estack"] == 0x20002000,
    "Unexpected initial stack",
)
require(
    header[3] == (symbols["Reset_Handler"] | 1), "ELF entry and reset vector differ"
)
require(symbols["_estack"] - symbols["_ebss"] >= 2048, "Insufficient stack headroom")

pins = {
    "PF2": "NRST",
    "PA0": "ENC_A",
    "PA1": "ENC_B",
    "PA2": "UART_TX",
    "PA3": "UART_RX",
    "PA4": "VM_ADC",
    "PA5": "FAULT_H",
    "PA6": "STEP_MCU",
    "PA7": "DIR_MCU",
    "PB0": "ARM_H",
    "PB1": "TX_EN",
    "PB2": "BRIDGE_EN_H",
    "PB9": "RTN",
    "PA13": "SWDIO",
    "PA14-BOOT0": "SWCLK",
}
clutch_image = app.name.endswith("-clutch")
netlist = here.parents[1] / "electronics/pod-phase/connections.csv"
if clutch_image:
    pins.update(
        PB9="V3V3",
        PB6="RTN",
        PA8="CL_ENG_N",
        PA9="CL_REL_N",
        PA10="CL_ENG_STB",
        PA11="CL_REL_STB",
    )
    netlist = here.parents[1] / "electronics/clutch-reader/main/connections.csv"


def board_nets(path):
    # KiCad's native serializer indents top-level footprints and their pads.
    text = path.read_text()
    footprints = [
        f
        for f in text.split("\n\t(footprint ")[1:]
        if '(property "Reference" "U1"' in f
    ]
    require(len(footprints) == 1, "Expected one real STM32 footprint in the PCB")
    actual = {}
    for pad in footprints[0].split("\n\t\t(pad ")[1:]:
        block = pad.split("\n\t\t)", 1)[0]
        pin = re.search(r'\(pinfunction "([^"]+)"\)', block)
        net = re.search(r'\(net \d+ "([^"]+)"\)', block)
        if pin and net and pin[1] in pins:
            actual[pin[1]] = net[1].lstrip("/")
    return actual


if clutch_image:
    netlist = here.parents[1] / "electronics/clutch-reader/main/pod-clutch.kicad_pcb"
    actual = board_nets(netlist)
else:
    with netlist.open(newline="") as inp:
        rows = list(csv.reader(inp))
    actual = {
        pin: net.lstrip("/") for ref, _, pin, net in rows if ref == "U1" and pin in pins
    }
require(actual == pins, f"MCU pin contract differs from the released board: {actual}")
inputs = [
    "main.c",
    "epoch.c",
    "board.h",
    "sensors.h",
    "g031.ld",
    "sources.json",
    "../pod.c",
    "../pod.h",
    "../clutch.h",
    "../wire.c",
    "../../../hardware/actuator/firmware/core/epoch_flash.c",
    "../../../hardware/actuator/firmware/core/epoch_flash.h",
]
report = {
    "target": "STM32G031K8T6 / Cortex-M0+",
    "board": "Rev D guarded dual-fork" if clutch_image else "Rev C phase board",
    "verified_mcu_pins": actual,
    "toolchain": subprocess.check_output(
        [prefix + "gcc", "--version"], text=True
    ).splitlines()[0],
    "checks": [
        "ELF architecture, load regions and entry",
        "BIN bytes match the ELF load payload",
        "reset, fault, timer and EXTI/UART vector bindings",
        "RAM and journal reservation",
        "board pin net names",
    ],
    "flash_payload_bytes": len(raw),
    "elf_sha256": digest(elf),
    "bin_sha256": digest(raw),
    "bss_bytes": symbols["_ebss"] - symbols["_sbss"],
    "remaining_ram_bytes": symbols["_estack"] - symbols["_ebss"],
    "segments": loads,
    "journal_start": "0x0800e000",
    "journal_bytes": 8192,
    "netlist_sha256": digest(netlist.read_bytes()),
    "board_source": str(netlist.relative_to(here.parents[1])),
    "source_sha256": {name: digest((here / name).read_bytes()) for name in inputs},
    "execution": "Cross-compiled and statically inspected. Peripheral behavior requires hardware testing.",
}
app.with_suffix(".json").write_text(json.dumps(report, indent=2) + "\n")
print(
    f"Verified {len(raw)} image bytes, {report['remaining_ram_bytes']} bytes RAM above BSS, {len(actual)} board pin assignments"
)
