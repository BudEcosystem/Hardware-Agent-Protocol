"""Check independent release builds, SDK revisions, ADC pin wiring and UF2 payload."""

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
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SDK = "bddd20f928ce76142793bef434d4f75f4af6e433"
TINY = "86ad6e56c1700e85f1c5678607a762cfe3aa2f47"


def check(flag, msg):
    if not flag:
        raise ValueError(msg)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    for arg in ("build", "compare", "sdk"):
        ap.add_argument("--" + arg, required=True, type=Path)
    ap.add_argument("--prefix", default="arm-none-eabi-")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    for d, revision in ((a.sdk, SDK), (a.sdk / "lib/tinyusb", TINY)):
        check(
            subprocess.check_output(
                ["git", "-C", d, "rev-parse", "HEAD"], text=True
            ).strip()
            == revision,
            "Unexpected SDK",
        )
    elf = a.build / "triact_focus_sensor.elf"
    binfile = a.build / "triact_focus_sensor.bin"
    firmware = binfile.read_bytes()
    check(
        firmware == (a.compare / binfile.name).read_bytes(),
        "Independent flash builds differ",
    )
    raw = elf.read_bytes()
    check(
        raw[:6] == b"\x7fELF\x01\x01" and struct.unpack_from("<H", raw, 18) == (40,),
        "Expected little-endian ARM ELF32",
    )
    stack, reset = struct.unpack_from("<II", firmware, 256)
    check(
        0x20000000 < stack <= 0x20042000
        and reset & 1
        and 0x10000100 < reset < 0x10000000 + len(firmware),
        "Invalid RP2040 vectors",
    )
    symbols = subprocess.check_output(
        [a.prefix + "nm", "--defined-only", elf], text=True
    )
    for name in (
        "main",
        "adc_init",
        "focus_request_byte",
        "focus_park_reply",
        "focus_reply",
        "watchdog_enable",
        "stdio_usb_init",
        "pico_get_unique_board_id",
        "get_rand_64",
    ):
        check(re.search(r"\b" + name + "$", symbols, re.M), "Missing " + name)
    with tempfile.TemporaryDirectory() as t:
        fresh = Path(t) / "image.bin"
        subprocess.run([a.prefix + "objcopy", "-Obinary", elf, fresh], check=True)
        check(fresh.read_bytes() == firmware, "ELF flash sections mismatch")
    spec = importlib.util.spec_from_file_location(
        "uf2", ROOT / "hardware/actuator/firmware/tools/bin2uf2.py"
    )
    uf2 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(uf2)
    container = uf2.encode(firmware)
    check(
        uf2.decode(container) == firmware + b"\xff" * (-len(firmware) % 256),
        "UF2 decode mismatch",
    )
    pin_names = {
        "EMITTER": "EMITTER_COMMAND",
        "PARK_COM": "GP3_DRIVE",
        "PARK_NC": "GP4_NC",
        "PARK_NO": "GP5_NO",
        "COLLECTOR_ADC": "COLLECTOR_ADC",
        "SHUNT_ADC": "SHUNT_ADC",
        "ANODE_ADC": "ANODE_ADC",
        "VSYS_ADC": "ONBOARD_VSYS_DIV3",
    }
    code = (HERE / "pico.c").read_text()
    pins = {
        int(v): pin_names[n]
        for n, v in re.findall(r"^#define GP_(\w+) (\d+)u$", code, re.M)
    }
    with (HERE / "wiring.csv").open() as f:
        wired = {
            int(r["terminal"][2:]): r["net"]
            for r in csv.DictReader(f)
            if r["component"] == "PICO" and r["terminal"].startswith("GP")
        }
    check(pins == wired and len(wired) == 8, "GPIO wiring mismatch")
    board = ROOT / "triAct/electronics/focus-reader/connections.csv"
    with board.open() as f:
        rows = list(csv.reader(f))[1:]
    expected_nets = {
        2: "GP2_GATE",
        3: "GP3_DRIVE",
        4: "GP4_NC",
        5: "GP5_NO",
        26: "ADC0_C",
        27: "ADC1_SHUNT",
        28: "ADC2_A",
    }
    for pin, net in expected_nets.items():
        check(
            pin in wired
            and any(r[0] == "U1" and r[2:] == [f"GP{pin}", net] for r in rows),
            "GPIO routing mismatch at GP" + str(pin),
        )
    check(
        {r[2]: r[3] for r in rows if r[0] == "J2"}
        == {"COM": "PARK_DRIVE", "NC": "PARK_NC", "NO": "PARK_NO"},
        "Park connector mismatch",
    )
    inputs = (
        "CMakeLists.txt",
        "pico.c",
        "wire.c",
        "wire.h",
        "wiring.csv",
        "witness.py",
        "endpoint.py",
        "test_sensor.py",
    )
    report = dict(
        target="original non-W Raspberry Pi Pico, RP2040",
        sdk=SDK,
        tinyusb=TINY,
        compiler=subprocess.check_output(
            [a.prefix + "gcc", "--version"], text=True
        ).splitlines()[0],
        verified_independent_flash_images=2,
        flash_bytes=len(firmware),
        binary_sha256=sha(binfile),
        elf_sha256=sha(elf),
        uf2_sha256=hashlib.sha256(container).hexdigest(),
        vectors={"stack": hex(stack), "reset": hex(reset)},
        pins=wired,
        routed_nets_sha256=sha(board),
        source_sha256={n: sha(HERE / n) for n in inputs},
        hardware_used=False,
    )
    a.out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(binfile, a.out / "Focus-witness.bin")
    shutil.copyfile(elf, a.out / "Focus-witness.elf")
    (a.out / "Focus-witness.uf2").write_bytes(container)
    (a.out / "release.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(firmware)} verified flash bytes; {report['binary_sha256']}")


if __name__ == "__main__":
    main()
