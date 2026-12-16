"""Match Pico pins and mux selection to the carrier, verify ELF/BIN/UF2 and record a release."""

import argparse
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SDK_REV = "bddd20f928ce76142793bef434d4f75f4af6e433"
TINYUSB_REV = "86ad6e56c1700e85f1c5678607a762cfe3aa2f47"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("build", type=Path)
    p.add_argument("--compare", type=Path, help="Second independent build")
    p.add_argument("--sdk", type=Path, required=True)
    p.add_argument("--prefix", default="arm-none-eabi-")
    p.add_argument("--release", action="store_true")
    p.add_argument("--release-dir", type=Path, help="Archive this verified optional image in a sibling directory")
    args = p.parse_args()
    for path, rev in ((args.sdk, SDK_REV), (args.sdk / "lib/tinyusb", TINYUSB_REV)):
        require(
            subprocess.check_output(
                ["git", "-C", path, "rev-parse", "HEAD"], text=True
            ).strip()
            == rev,
            f"SDK revision mismatch at {path}",
        )
    pins = {
        net: int(pin)
        for net, pin in re.findall(
            r"^#define GP_(\w+) (\d+)u$", (HERE / "pins.h").read_text(), re.M
        )
    }
    wiring = ROOT / "triAct/electronics/hub-controller/connections.csv"
    with wiring.open() as f:
        rows = list(csv.DictReader(f))
    physical = {
        r["Net"]: int(r["Pin function"][2:])
        for r in rows
        if r["Reference"] == "U1"
        and re.fullmatch(r"GP\d+", r["Pin function"])
        and r["Net"] != "-"
    }
    require(pins == physical and len(pins) == 26, "Firmware/PCB GPIO mismatch")
    pdata = {(r["Reference"], r["Pin function"]): r["Net"] for r in rows}
    for i in range(8):
        for ref, pad, net in (
            ("U4", "Q" + chr(65 + i), f"RQ{i + 1}"),
            ("U2", f"Y{i}", f"AX0{i + 1}_RX"),
            ("U3", f"Y{i}", f"AX0{i + 1}_DIR"),
        ):
            require(
                pdata.get((ref, pad)) == net,
                f"Unexpected carrier assignment for {ref}.{pad}",
            )
    elf = args.build / "triact_hub.elf"
    binary = args.build / "triact_hub.bin"
    data = binary.read_bytes()
    header = elf.read_bytes()[:52]
    require(
        header[:6] == b"\x7fELF\x01\x01"
        and struct.unpack_from("<H", header, 18)[0] == 40,
        "Expected little-endian ARM ELF32",
    )
    stack, reset = struct.unpack_from("<II", data, 256)
    require(
        0x20000000 < stack <= 0x20042000
        and 0x10000100 < reset < 0x10000000 + len(data)
        and reset & 1,
        "Invalid Cortex-M0+ application vectors",
    )
    require(len(data) < 2 * 1024 * 1024, "Image exceeds original Pico flash")
    symbols = subprocess.check_output(
        [args.prefix + "nm", "--defined-only", elf], text=True
    )
    for name in (
        "main",
        "hub_byte",
        "hub_tick",
        "uart_init",
        "stdio_usb_init",
        "adc_init",
    ):
        require(re.search(r"\b" + name + r"$", symbols, re.M), "Image missing " + name)
    import tempfile

    with tempfile.TemporaryDirectory() as temp:
        fresh = Path(temp) / "flash.bin"
        subprocess.run([args.prefix + "objcopy", "-Obinary", elf, fresh], check=True)
        require(fresh.read_bytes() == data, "ELF sections differ from BIN")
    spec = importlib.util.spec_from_file_location(
        "uf2", ROOT / "hardware/actuator/firmware/tools/bin2uf2.py"
    )
    uf2 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(uf2)
    container = uf2.encode(data)
    require(
        uf2.decode(container) == data + b"\xff" * (-len(data) % 256),
        "UF2 did not round trip",
    )
    if args.compare:
        require(
            data == (args.compare / "triact_hub.bin").read_bytes(),
            "Independent flash images differ",
        )
    report = {
        "sdk": SDK_REV,
        "tinyusb": TINYUSB_REV,
        "compiler": subprocess.check_output(
            [args.prefix + "gcc", "--version"], text=True
        ).splitlines()[0],
        "image_bytes": len(data),
        "gpio_checked": len(pins),
        "routed_port_assignments_checked": 24,
        "initial_stack": hex(stack),
        "reset_vector": hex(reset),
        "independently_rebuilt_bin": bool(args.compare),
        "bin_sha256": sha(binary),
        "elf_sha256": sha(elf),
        "uf2_sha256": hashlib.sha256(container).hexdigest(),
        "source_sha256": {
            str(path.relative_to(ROOT)): sha(path)
            for path in [
                HERE / name
                for name in ("CMakeLists.txt", "pico.c", "pins.h", "hub.c", "hub.h")
            ]
            + [HERE.parent / "pod.h", ROOT / "triAct/loader/loader.h", wiring]
        },
    }
    if args.release or args.release_dir:
        require(args.compare is not None, "Release requires two matching flash images")
        out = args.release_dir or HERE / "review"
        out.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(binary, out / "TriAct-Pico-hub.bin")
        shutil.copyfile(elf, out / "TriAct-Pico-hub.elf")
        (out / "TriAct-Pico-hub.uf2").write_bytes(container)
        (out / "TriAct-Pico-hub.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
