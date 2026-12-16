"""Check released KiCad exports, real pin maps, switched logic and worst rail corners."""

import csv
import hashlib
import itertools
import json
from pathlib import Path
from xml.etree import ElementTree as ET

P = Path(__file__).resolve().parent
E = P.parent


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def csv_pins(path):
    with path.open() as f:
        return {(r["Reference"], int(r["Pin"])): r["Net"] for r in csv.DictReader(f)}


def native(board):
    review = P / "review" / board
    xml = ET.parse(review / "nets.xml")
    pins = {
        (n.get("ref"), int(n.get("pin"))): net.get("name").lstrip("/")
        for net in xml.findall("nets/net")
        for n in net.findall("node")
    }
    for key, val in csv_pins(P / board / "connections.csv").items():
        assert (
            pins[key] == val if val != "-" else pins[key].startswith("unconnected-")
        ), key
    drc = json.loads((review / "drc.json").read_text())
    erc = json.loads((review / "erc.json").read_text())
    assert not any(
        drc[k] for k in ("violations", "unconnected_items", "schematic_parity")
    )
    assert not any(s["violations"] for s in erc["sheets"])
    return pins


def check_pins(pins, ref, mapping):
    for n, v in mapping.items():
        assert pins[ref, n] == v, (ref, n, pins.get((ref, n)), v)


def verification():
    a = native("adapter")
    s = native("shim")
    host = csv_pins(E.parent / "loader/electronics/connections.csv")
    tile = csv_pins(E / "axis-power-loader/connections.csv")
    side = csv_pins(E / "dock-interposer/connections.csv")
    hub = csv_pins(E / "hub-controller/connections.csv")
    check_pins(
        host, "U1", {9: "MOT_OK", 10: "CHAIN_OK", 32: "AUX_REQ", 34: "-", 38: "HRET"}
    )
    check_pins(host, "R34", {1: "HRET", 2: "MRET"})
    check_pins(host, "J1", {5: "MOT12", 6: "MRET"})
    check_pins(
        host,
        "J2",
        {
            1: "MOT12",
            2: "MRET",
            3: "V3",
            4: "AUX_TX",
            5: "AUX_RX",
            6: "AUX_DIR",
            7: "AX_PERMIT",
        },
    )
    check_pins(
        host,
        "U11",
        {
            1: "CHAIN_OK",
            2: "MOT_OK",
            3: "HARD_OK",
            8: "AX_PERMIT",
            9: "HARD_OK",
            10: "AUX_REQ",
        },
    )
    check_pins(hub, "K1", {1: "L_MOTION", 3: "L_PROT"})
    check_pins(hub, "U20", {15: "L_PROT", 16: "L_PROT"})
    check_pins(hub, "J24", {5: "L_MOTION", 6: "L_GND"})
    check_pins(side, "J1", {2: "CTRL_0V"})
    check_pins(side, "J10", {5: "E_SOURCE", 6: "E_RTN"})
    check_pins(side, "J11", {5: "E_LOAD", 6: "E_RTN"})
    check_pins(side, "K3", {43: "E_SOURCE", 44: "E_MID"})
    check_pins(side, "K4", {43: "E_MID", 44: "E_LOAD"})
    for n, leg in ((1, "XA"), (2, "XB")):
        check_pins(side, f"K{n}", {63: "COIL12", 64: f"ON_RAW_{leg}"})
        check_pins(a, f"K{n}", {1: f"{leg}_RETURN", 2: f"{leg}_LED"})
    check_pins(a, "K1", {3: "FUSED_SOURCE", 4: "SERIES_MID"})
    check_pins(a, "K2", {3: "SERIES_MID", 4: "AUTH_SOURCE"})
    check_pins(
        a,
        "U1",
        {
            1: "AUTH_SOURCE",
            2: "AUTH_SOURCE",
            7: "V3",
            8: "MRET",
            9: "MRET",
            15: "AUX12",
            16: "AUX12",
            17: "MRET",
        },
    )
    check_pins(a, "J3", {1: "FUSED_SOURCE"})
    check_pins(a, "U2", {1: "AUX_RAW", 2: "MRET", 3: "V3", 5: "SENSE", 6: "V3"})
    check_pins(a, "R7", {1: "AUX12", 2: "SENSE"})
    check_pins(a, "R8", {1: "SENSE", 2: "MRET"})
    check_pins(a, "J2", {1: "AUX12", 7: "TILE_PERMIT"})
    for n in range(2, 7):
        assert a["J1", n] == a["J2", n] == host["J2", n]
    for n in (1, 7):
        assert a["J1", n].startswith("unconnected")
        assert list(a.values()).count(a["J1", n]) == 1
    check_pins(
        tile,
        "J1",
        {
            1: "MOT12",
            2: "MRET",
            3: "V3_PRI",
            4: "TXD",
            5: "RXD",
            6: "DIR_EN",
            7: "HARD_PERMIT",
        },
    )
    check_pins(tile, "J3", {1: "HK12", 2: "HRET"})
    check_pins(tile, "D3", {1: "MOT_PROT", 2: "MOT12"})
    check_pins(tile, "U1", {1: "MRET", 2: "MOT_PROT"})
    for n in range(1, 6):
        assert a["J5", n] == s["J3", n]
    check_pins(s, "J1", {9: "GLASS_PAD", 10: "CHAIN_PAD"})
    check_pins(s, "J2", {12: "REQ_PAD", 14: "AUX_PAD", 18: "GND_PAD"})
    for i, (src, dest) in enumerate(
        [
            ("GLASS_PAD", "GLASS_IN"),
            ("CHAIN_PAD", "CHAIN_IN"),
            ("REQ_PAD", "REQ_IN"),
            ("AUX_REPORT", "AUX_PAD"),
            ("GND_PAD", "AUX_PAD"),
            ("AUX_PAD", "SENSE_RETURN"),
        ],
        1,
    ):
        check_pins(s, "R" + str(i), {1: src, 2: dest})
    for leg in ["XA", "XB"]:
        for name in [leg + "_LED", leg + "_RETURN"]:
            assert sum(n == name for n in a.values()) == 2
    for ref, expected in [
        ("R10", ("GLASS_IN", "V3")),
        ("R11", ("CHAIN_IN", "MRET")),
        ("R12", ("REQ_IN", "MRET")),
        ("R13", ("TILE_PERMIT", "MRET")),
        ("R14", ("MONITOR", "AUX_REPORT")),
        ("R15", ("SENSE_RETURN", "MRET")),
    ]:
        check_pins(a, ref, dict(enumerate(expected, 1)))

    # Drive actual gate *pin numbers*. Open harness lines take their physical bias;
    # do not infer output from a software success flag.
    cases = 0
    allowed = 0
    for supply, src, glass, chain, req in itertools.product((False, True), repeat=5):
        for broken in itertools.product((False, True), repeat=5):
            levels = {
                "V3": supply,
                "MRET": False,
                "AUX_RAW": src and supply,
                "GLASS_IN": glass if not broken[0] else True,
                "CHAIN_IN": chain and not broken[1],
                "REQ_IN": req and not broken[2],
            }
            levels[a["U3", 4]] = supply and not levels[a["U3", 2]]
            for i, j, y in [(1, 2, 3), (4, 5, 6), (9, 10, 8), (12, 13, 11)]:
                levels[a["U4", y]] = (
                    supply and levels[a["U4", i]] and levels[a["U4", j]]
                )
            pad = levels["MONITOR"] and not broken[3]
            levels["SENSE_RETURN"] = pad and not broken[4]
            levels[a["U5", 4]] = supply and levels[a["U5", 1]] and levels[a["U5", 2]]
            assert levels["TILE_PERMIT"] == bool(
                supply and src and chain and req and not glass and not any(broken)
            )
            cases += 1
            allowed += int(levels["TILE_PERMIT"])
    assert cases == 1024 and allowed == 1
    # Each one failed-short/disconnected pole must still be interrupted by
    # its healthy released series partner. Two shorted outputs are an exposed fault.
    ssr = {
        mode: [
            (xa or mode in ("A short", "both short"))
            and (xb or mode in ("B short", "both short"))
            for xa, xb in itertools.product([False, True], repeat=2)
        ]
        for mode in ("healthy", "A short", "B short", "both short")
    }
    assert (
        all(not ssr[m][0] for m in ("healthy", "A short", "B short"))
        and ssr["both short"][0]
    )

    falling = []
    rising = []
    for u, rt, rb, ii, h in itertools.product(
        [0.405 * 0.98, 0.405 * 1.02],
        [243000 * 0.99, 243000 * 1.01],
        [10000 * 0.99, 10000 * 1.01],
        [-25e-9, 25e-9],
        [0, 0.03],
    ):
        falling.append(u * (1 + rt / rb) + ii * rt)
        rising.append(u * (1 + h) * (1 + rt / rb) + ii * rt)
    r_on = 2 * 0.18 + 0.25
    rfuse = 0.22
    rwire = 0.30
    i = 0.50
    vmax = max(rising)
    vmin = min(falling)
    out = {
        "source": "pin-level exported design and announced engineering bounds; physical measurements outstanding",
        "cases": cases,
        "permitted": allowed,
        "shorted_photoMOS_truth_00_01_10_11": ssr,
        "falling_V": [vmin, max(falling)],
        "largest_guaranteed_pickup_V": vmax,
        "nominal_falling_V": 0.405 * (1 + 243 / 10),
        "supervisor_release_ms": [12, 28],
        "tap_to_adapter_drop_budget_V": {
            "SSR_pair_at_0.5A": 2 * 0.18 * i,
            "eFuse_max": 0.25 * i,
            "field_wire_pcb_connectors_including_original_return": rwire * i,
            "hot_fuse_and_holder": rfuse * i,
        },
        "stage_group_source_at_tap_min_V": vmax + i * (r_on + rwire + rfuse),
        "TMR_min_before_falling_trip_V": vmin - 0.50 - 0.05,
        "TMR_min_with_11p6V_at_tap": 11.6 - i * (r_on + rwire + rfuse) - 0.50 - 0.05,
        "budget_A": {
            "tile": 0.478,
            "bleed_at_12p6_V": 12.6 / (680 * 0.99),
            "total_limit_for_drop_model": i,
            "eFuse_nominal": 12 / 18.2,
        },
        "proof_LED_mA": [1000 * (11.4 - 1.5) / (1818 + 100), 1000 * 12.6 / 1782],
        "disconnected_GLASS_at_3V_min_V": 3 - 0.5e-6 * (221000 * 1.01),
        "legacy_GLASS_short_new_lead_low_at_3V": 3
        * (27000 * 0.99)
        / (27000 * 0.99 + 10000 * 1.01),
        "maximum_GLASS_low_at_3p6V_with_0p4V_driver_and_40mV_reference_shift": 0.44
        + (3.6 - 0.44) * (27270 / (27270 + 218790))
        + 0.5e-6 * 27270,
        "eFuse_off_configuration": "V3 absent pulled down by 10k; U1 fixed-polarity common RTN/GND per rated harness",
        "new_digital_refs": {
            "GLASS": "loader U1.9 / GP6",
            "CHAIN": "U1.10 / GP7",
            "REQ": "U1.32 / GP27",
            "AUX": "U1.34 / GP28",
        },
    }
    assert out["budget_A"]["tile"] + out["budget_A"]["bleed_at_12p6_V"] + 0.002 < i
    assert out["proof_LED_mA"][0] >= 5 and out["TMR_min_before_falling_trip_V"] > 9
    assert (
        out["legacy_GLASS_short_new_lead_low_at_3V"] > 2
        and out["maximum_GLASS_low_at_3p6V_with_0p4V_driver_and_40mV_reference_shift"]
        < 0.88
    )
    out["files"] = {
        str(f.relative_to(E.parent)): digest(f)
        for f in [
            *(
                P / n / (n + ext)
                for n in ("adapter", "shim")
                for ext in (".kicad_sch", ".kicad_pcb")
            ),
            E.parent / "loader/electronics/loader-carrier.kicad_pcb",
            E / "axis-power-loader/axis-power-loader.kicad_pcb",
            E / "hub-controller/hub-controller.kicad_pcb",
            E / "dock-interposer/dock-interposer.kicad_sch",
        ]
    }
    return out


if __name__ == "__main__":
    print(json.dumps(verification(), indent=2))
