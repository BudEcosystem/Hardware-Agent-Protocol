"""Check the installed rack's idle/drive power paths across actual KiCad netlists."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
ELECTRONICS = HERE.parent
SCHEMATICS = {
    "hub": ELECTRONICS / "hub-controller/hub-controller.kicad_sch",
    "panel": ELECTRONICS / "hub-interface/hub-interface.kicad_sch",
    "tile": ELECTRONICS / "axis-power/axis-power.kicad_sch",
    "loader": ELECTRONICS.parent / "loader/electronics/loader-carrier.kicad_sch",
    "pod": ELECTRONICS / "pod-internal/pod-internal.kicad_sch",
}
FIELD = ("LOG12", "RTN", "RS485_P", "RS485_N", "VM_SW")
HARNESS = ELECTRONICS / "axis-power-loader/harness.csv"


def read_schematic(cli, path, xml):
    subprocess.run(
        [
            cli,
            "sch",
            "export",
            "netlist",
            "--format",
            "kicadxml",
            "-o",
            str(xml),
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return {
        (node.attrib["ref"], int(node.attrib["pin"])): net.attrib["name"].lstrip("/")
        for net in ElementTree.parse(xml).findall("./nets/net")
        for node in net.findall("node")
        if node.attrib["pin"].isdecimal()
    }


def same(board, *pins):
    values = [board[pin] for pin in pins]
    if len(set(values)) != 1 or values[0].startswith("unconnected-"):
        raise ValueError(f"Disconnected path {pins}: {values}")
    return values[0]


def check_aux_harness(tile):
    """Check the fabricator's breakouts and pin-to-pin terminations against the circuit."""
    with HARNESS.open(newline="") as src:
        rows = list(csv.DictReader(src))
    leads = {
        r["Origin"]: (r["Wire"].split()[0], r["Intermediate"], r["Destination"])
        for r in rows
    }
    expected = {}
    for pin, rail in ((1, "HK12"), (2, "HRET")):
        expected[f"EXT field contact {pin}"] = (
            rail,
            f"{rail} WAGO 221-413 port 1",
            "common",
        )
        expected[f"{rail} WAGO port 2"] = (
            rail,
            "existing six-way lead",
            f"loader carrier J1.{pin}",
        )
        expected[f"{rail} WAGO port 3"] = (
            tile["J3", pin],
            f"PHR-2 cavity {pin}",
            f"AX09 J3.{pin}",
        )
    for pin, rail in enumerate(("RS485_P", "RS485_N", "MOT12", "MRET"), 3):
        expected[f"EXT field contact {pin}"] = (
            rail,
            "unsplit original conductor",
            f"loader carrier J1.{pin}",
        )
    for pin in range(1, 8):
        expected[f"loader J2.{pin}"] = (
            tile["J1", pin],
            f"J1 keyed seven-way cavity {pin}",
            f"AX09 J1.{pin}",
        )
    for pin, net in enumerate(FIELD, 1):
        expected[f"AX09 J2.{pin}"] = (
            net,
            "existing PHR-5 condenser field loom",
            f"pod contact {pin}",
        )
    if len(leads) != len(rows) or leads != expected:
        wrong = [
            k for k in expected.keys() | leads.keys() if expected.get(k) != leads.get(k)
        ]
        raise ValueError(
            f"AX09 harness schedule has duplicate or mismatched terminations: {wrong}"
        )
    return {
        "terminations_checked": len(rows),
        "sha256": hashlib.sha256(HARNESS.read_bytes()).hexdigest(),
    }


def corrected_aux(house, motor, tile, pod):
    """Trace the added keyed two-wire takeoff and the original motion connector."""
    if tile["J3", 1] != house or tile["J1", 1] != motor:
        raise ValueError("AX09 harness sources disagree with the loader rails")
    if tile["J3", 2] != "HRET" or tile["J1", 2] != "MRET":
        raise ValueError("AX09 housekeeping and motor harness returns are crossed")
    for jack, diode, converter in (("J1", "D3", "U1"), ("J3", "D2", "U8")):
        same(tile, (jack, 1), (diode, 2))
        same(tile, (diode, 1), (converter, 2))
        same(tile, (jack, 2), (converter, 1))
    house_out = same(tile, ("U8", 6), ("U2", 1), ("U6", 1), ("U6", 2))
    motor_out = same(tile, ("U1", 6), ("U7", 1), ("U7", 2), ("K1", 2), ("Q3", 2))
    if house_out == motor_out:
        raise ValueError("AX09 isolated motor and housekeeping positives are joined")
    same(tile, ("U8", 7), ("U1", 7), ("J2", 2), ("U3", 9))
    same(tile, ("U2", 3), ("U3", 16), ("U4", 8), ("U5", 8), ("U6", 7))
    same(tile, ("U6", 15), ("J2", 1), ("R20", 1))
    same(tile, ("U7", 15), ("K1", 10))
    same(tile, ("K1", 5), ("J2", 5))
    same(tile, ("J1", 7), ("U4", 2), ("U5", 2))
    same(tile, ("U4", 6), ("Q2", 1))
    same(tile, ("Q4", 1), ("R20", 2))
    same(tile, ("Q4", 3), ("Q2", 2))
    same(tile, ("Q2", 3), ("Q3", 1))
    same(tile, ("Q3", 3), ("R18", 1))
    same(tile, ("R18", 2), ("U7", 7))
    same(tile, ("U5", 6), ("R5", 1))
    same(tile, ("R5", 2), ("Q1", 1))
    same(tile, ("Q1", 2), ("Q4", 3))
    same(tile, ("Q1", 3), ("K1", 9))
    for pin, net in enumerate(FIELD, 1):
        if (tile["J2", pin], pod["J1", pin]) != (net, net):
            raise ValueError(f"Revised AX09 field harness disagrees at contact {pin}")


def audit(cli, *, revised=False):
    sources = dict(SCHEMATICS)
    if revised:
        sources["aux"] = ELECTRONICS / "axis-power-loader/axis-power-loader.kicad_sch"
    with tempfile.TemporaryDirectory() as t:
        boards = {
            name: read_schematic(cli, path, Path(t) / (name + ".xml"))
            for name, path in sources.items()
        }
    hub, panel, tile, loader, pod = (
        boards[name] for name in ("hub", "panel", "tile", "loader", "pod")
    )
    # The static logic model starts at the live DC input and the separate switched
    # EXT relay. The physical sources and the pod endpoints come from these pins.
    same(hub, ("U21", 6), ("U19", 1))
    same(hub, ("U19", 15), ("J24", 1))
    same(hub, ("U19", 8), ("J24", 2))
    same(hub, ("U20", 15), ("K1", 3))
    same(hub, ("K1", 1), ("J24", 5))
    same(hub, ("U20", 8), ("J24", 6))
    ext_pairs = [
        ("L_CTRL", "HK12"),
        ("H_GND", "HRET"),
        ("L_P", "UP_P"),
        ("L_N", "UP_N"),
        ("L_MOTION", "MOT12"),
        ("L_GND", "MRET"),
    ]
    for pin, names in enumerate(ext_pairs, 1):
        if (hub["J24", pin], loader["J1", pin]) != names:
            raise ValueError(
                f"EXT pin {pin} does not join the expected rails or data pair"
            )
    same(loader, ("J1", 2), ("R34", 1))
    same(loader, ("J1", 6), ("R34", 2))
    always_on, switched = loader["J1", 1], loader["J1", 5]
    if always_on == switched:
        raise ValueError("Loader housekeeping and motion inputs are joined.")
    same(tile, ("J1", 1), ("U1", 2))
    same(tile, ("U1", 6), ("U2", 1), ("U6", 1), ("U6", 2), ("U7", 1), ("U7", 2))
    same(tile, ("U2", 3), ("U3", 16), ("U6", 7))
    same(tile, ("U6", 15), ("J2", 1))
    same(tile, ("U7", 15), ("K1", 10))
    same(tile, ("K1", 5), ("J2", 5))
    same(pod, ("J1", 1), ("U3", 5), ("U3", 4))
    same(pod, ("U3", 6), ("L1", 1))
    same(pod, ("L1", 2), ("U1", 4), ("U2", 8))
    same(pod, ("J1", 5), ("U4", 1))
    for pin, net in enumerate(FIELD, 1):
        if (tile["J2", pin], pod["J1", pin]) != (net, net):
            raise ValueError(f"Tile to pod harness disagrees at {pin}.")
    for axis in range(1, 9):
        same(hub, (f"J{axis}", 1), ("U21", 2))
        for pin, net in enumerate(FIELD, 1):
            n = 5 * (axis - 1) + pin
            field = same(hub, (f"J{axis + 10}", pin), ("J20", n))
            through = same(panel, ("J1", n), ("J2", n))
            if field != f"AX{axis:02}_{net}" or through != field:
                raise ValueError(f"Stand branch {axis} crosses {field}, pin {pin}.")
    for n, name in enumerate(
        ("DATUM_SEND", "DATUM_RETURN", "CEILING_SEND", "CEILING_RETURN"), 41
    ):
        if same(panel, ("J1", n), ("J2", n)) != name or hub["J20", n] != name:
            raise ValueError(f"Focus hard limit cross-connect disagrees at pin {n}.")
    if len({panel["J1", n] for n in range(1, 45)}) != 44:
        raise ValueError(
            "Rear wiring joins separate motor branches or focus-limit conductors."
        )
    feed = loader["J2", 1]
    same(loader, ("J2", 7), ("U11", 8))
    same(loader, ("U11", 9), ("U11", 3))
    if feed not in (always_on, switched):
        raise ValueError("Unknown AX09 converter source, trace the new power topology.")
    if revised:
        corrected_aux(always_on, feed, boards["aux"], pod)
        harness = [
            ("MOT12", "MOT12"),
            ("MRET", "MRET"),
            ("V3", "V3_PRI"),
            ("AUX_TX", "TXD"),
            ("AUX_RX", "RXD"),
            ("AUX_DIR", "DIR_EN"),
            ("AX_PERMIT", "HARD_PERMIT"),
        ]
        for pin, nets in enumerate(harness, 1):
            if (loader["J2", pin], boards["aux"]["J1", pin]) != nets:
                raise ValueError(f"Loader seven-way cable mismatch at pin {pin}")
    failures = []
    rows = []
    for label, active, aux_permit in (
        ("idle", 0, False),
        ("focus", 1, False),
        ("cassette transfer", 9, False),
        ("condenser drive", 9, True),
        ("released", 0, False),
    ):
        states = []
        for axis in range(1, 10):
            primary = axis != 9 or feed == always_on or active == 9
            motor = primary and axis == active and (axis != 9 or aux_permit)
            logic_powered = primary or (axis == 9 and revised)
            if not logic_powered:
                fault = f"AX{axis:02} loses its MCU supply and field transceiver whenever EXT motion power is off."
                if fault not in failures:
                    failures.append(fault)
            states.append(
                dict(
                    axis=f"AX{axis:02}",
                    motor_converter_input_powered=primary,
                    pod_mcu_and_bus_powered=logic_powered,
                    field_transceiver_powered=logic_powered,
                    driver_vm_powered=motor,
                )
            )
        rows.append(
            dict(
                operation=label,
                active_port=active,
                loader_ax09_permit=aux_permit,
                axes=states,
            )
        )
    return dict(
        schema="triact.system-power/2",
        design="separate AX09 motor and housekeeping inputs"
        if revised
        else "standard single-input AX09 card on the routed loader",
        method="Steady-state source and enable tracing with nominal components, configured permits and healthy wiring.",
        schematic_sha256={
            name: hashlib.sha256(p.read_bytes()).hexdigest()
            for name, p in sources.items()
        },
        idle_readable_on_all_nine=not failures,
        failures=failures,
        ext_pin1=always_on,
        ext_pin5=switched,
        loader_axis_card_feed=feed,
        loader_axis_housekeeping_feed=always_on if revised else feed,
        **({"aux_harness": check_aux_harness(boards["aux"])} if revised else {}),
        states=rows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kicad-cli", default="kicad-cli")
    parser.add_argument(
        "--revised",
        action="store_true",
        help="Trace the AX09 split input PCB and two-wire HK12/HRET takeoff",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = audit(args.kicad_cli, revised=args.revised)
    report = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(report)
    else:
        print(report, end="")
    if result["failures"]:
        raise SystemExit("; ".join(result["failures"]))
