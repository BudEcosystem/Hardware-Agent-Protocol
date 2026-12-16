"""Check the shipping RP2040 vectors and run the native PTY firmware controls."""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import subprocess

HERE = Path(__file__).resolve().parent


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def boot_vectors(fw):
    sp, reset = struct.unpack_from("<II", fw, 256)
    assert 0x20000000 < sp <= 0x20042000
    assert (reset & 1) and 0x10000100 <= reset < 0x10000000 + len(fw)
    return sp, reset


def check_option_image(uf2, builds, record, *, retained=False):
    release = HERE / ("review/retained" if retained else "review/condenser-branch")
    stem = "loader-retained" if retained else "loader-split"
    binary = release / (stem + ".bin")
    image = binary.read_bytes()
    sp, reset = boot_vectors(image)
    flash = release / (stem + ".uf2")
    assert flash.read_bytes() == uf2.encode(image)
    assert uf2.decode(flash.read_bytes()) == image.ljust(
        (len(image) + 255) // 256 * 256, b"\xff"
    )
    if builds:
        dirs = [path.resolve() for path in builds]
        assert dirs[0] != dirs[1]
        for path in dirs:
            cfg = (path / "CMakeCache.txt").read_text().splitlines()
            assert "TRIACT_SPLIT_SUPPLY:BOOL=ON" in cfg
            assert (
                "TRIACT_RETAINED_CASSETTE:BOOL=" + ("ON" if retained else "OFF") in cfg
            )
            assert (path / "triact_loader.bin").read_bytes() == image
    inputs = [
        HERE / f
        for f in (
            "loader.c",
            "loader.h",
            "rp2040/main.c",
            "rp2040/motion_io.h",
            "rp2040/CMakeLists.txt",
            "../firmware/pod.h",
        )
    ]
    if retained:
        inputs.extend(
            HERE / f
            for f in (
                "retained_sequence.h",
                "rp2040/retained_pwm.h",
                "rp2040/retained-bench-pulses.h",
            )
        )
    result = {
        "target": "RP2040, Pico SDK 2.1.1, Arm GNU 13.2.Rel1, Release",
        "cmake_option": "TRIACT_SPLIT_SUPPLY=ON"
        + (" TRIACT_RETAINED_CASSETTE=ON" if retained else ""),
        "source_date_epoch": 1795305600,
        "scope": "Two independent build directories reproduced this image. Bench installation and flashing are outstanding.",
        "image_bytes": len(image),
        "stack_pointer": hex(sp),
        "reset_vector": hex(reset),
        "sha256": {
            str(f.relative_to(HERE)): digest(f) for f in [*inputs, binary, flash]
        },
    }
    if retained:
        result["pwm_profile"] = (
            "Retained bench waveform example, no fitted calibration. J11/J12/J13 use independent endpoints."
        )
    proof = release / "firmware.json"
    if record and builds:
        proof.write_text(json.dumps(result, indent=2) + "\n")
    assert json.loads(proof.read_text()) == result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--record", action="store_true", help="update the release verification JSON"
    )
    parser.add_argument(
        "--split-builds",
        type=Path,
        nargs=2,
        metavar=("FIRST", "SECOND"),
        help="compare the reviewed split image with two configured Pico builds",
    )
    parser.add_argument(
        "--retained-builds",
        type=Path,
        nargs=2,
        metavar=("FIRST", "SECOND"),
        help="compare the retained-cassette image with two configured Pico builds",
    )
    args = parser.parse_args()
    run = subprocess.run(
        ["make", "-C", str(HERE), "test"], text=True, capture_output=True, check=True
    )
    tested = [
        s.split(" ")[0]
        for s in run.stderr.splitlines()
        if s.startswith("test_") and s.endswith("ok")
    ]
    gpio_test = "test_actual_target_gpio_order_and_timer_hard_gate"
    assert gpio_test in tested and len(tested) >= 18, tested
    image = HERE / "review/loader-rp2040.bin"
    elf = HERE / "review/loader-rp2040.elf"
    fw = image.read_bytes()
    tool = HERE.parents[1] / "hardware/actuator/firmware/tools/bin2uf2.py"
    spec = importlib.util.spec_from_file_location("triact_uf2", tool)
    uf2 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(uf2)
    container = uf2.encode(fw)
    assert uf2.decode(container) == fw + b"\xff" * (-len(fw) % 256)
    flash = HERE / "review/loader-rp2040.uf2"
    if args.record:
        flash.write_bytes(container)
    assert flash.read_bytes() == container
    sp, reset = boot_vectors(fw)
    check_option_image(uf2, args.split_builds, args.record)
    check_option_image(uf2, args.retained_builds, args.record, retained=True)
    header = elf.read_bytes()[:64]
    assert (
        header[:6] == b"\x7fELF\x01\x01"
        and struct.unpack_from("<H", header, 18)[0] == 40
    )
    files = [
        "loader.c",
        "loader.h",
        "native.c",
        "rp2040/main.c",
        "rp2040/CMakeLists.txt",
        "rp2040/motion_io.h",
        "test_index_gpio.c",
        "test_loader.py",
        "test_contacts.py",
        "../firmware/pod.h",
        "client.py",
        "review/loader-rp2040.bin",
        "review/loader-rp2040.uf2",
        "review/loader-rp2040.elf",
    ]
    record = {
        "target": "RP2040, pico SDK 2.1.1, Arm GNU 13.2.Rel1",
        "boot_bytes": len(fw),
        "stack_pointer": hex(sp),
        "reset_vector": hex(reset),
        "native_tests": tested,
        "native_pty_tests": [name for name in tested if name != gpio_test],
        "index_pin_trace": json.loads(
            subprocess.check_output([HERE / "build/index-gpio-test"], text=True)
        ),
        "index_trace_scope": "Synthetic contacts and GPIO bank; identical loader sequencer, GPIO transition function and step IRQ used by the flashed target.",
        "sha256": {f: digest(HERE / f) for f in files},
        "scope": "Compiled image and native serial/sensor fixture. No board was energized and no glass was handled.",
    }
    saved = HERE / "review/verification.json"
    if args.record:
        saved.write_text(json.dumps(record, indent=2) + "\n")
    else:
        assert json.loads(saved.read_text()) == record, (
            "Sources, image or checks changed; rebuild and verify release"
        )
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
