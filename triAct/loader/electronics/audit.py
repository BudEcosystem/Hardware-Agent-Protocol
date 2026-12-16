"""Audit the netlist against module drawings, the C target and both inhibit paths."""

from __future__ import annotations

import csv
import hashlib
import re

import pcbnew as k


PICO_SIGNALS = {
    0: "EXT_TX",
    1: "EXT_RX",
    2: "EXT_DIR",
    3: "AUX_DIR",
    4: "AUX_TX",
    5: "AUX_RX",
    6: "MOT_OK",
    7: "CHAIN_OK",
    8: "SDA",
    9: "SCL",
    10: "X_STEP",
    11: "Y_STEP",
    12: "Z_STEP",
    13: "X_DIR",
    14: "Y_DIR",
    15: "Z_DIR",
    16: "JAW_RAW",
    17: "CLIP_RAW",
    18: "GATE_RAW",
    19: "RUN_REQ",
    20: "BRAKE_REQ",
    21: "X_REQ",
    22: "Y_REQ",
    26: "Z_REQ",
    27: "AUX_REQ",
}
# Pin positions on an original Pico H when viewed from the top, USB at the short end.
PICO_HEADER = {
    0: 1,
    1: 2,
    2: 4,
    3: 5,
    4: 6,
    5: 7,
    6: 9,
    7: 10,
    8: 11,
    9: 12,
    10: 14,
    11: 15,
    12: 16,
    13: 17,
    14: 19,
    15: 20,
    16: 21,
    17: 22,
    18: 24,
    19: 25,
    20: 26,
    21: 27,
    22: 29,
    26: 31,
    27: 32,
}
INPUTS = (
    "RACK X_CLEAR X_STAGE X_SLOT Y_STAGE Y_SLOT Z01 Z02 Z03 Z04 Z05 Z06 "
    "JAW_OPEN JAW_GRIP GRIP_GLASS STAGE_SEAT SLOT_SEAT CLIP_OPEN CLIP_CLOSED "
    "GATE_OPEN GATE_CLOSED Z_LOCK SINGLE STAGE_SAFE RECONCILE STAGE_EMPTY SLOT_EMPTY GRIP_EMPTY Z_FREE X_FLT Y_FLT Z_FLT"
).split()
GATES = [(1, 2, 3), (4, 5, 6), (9, 10, 8), (12, 13, 11)]


def check_hardware(pin, base):
    def label(ref, n):
        return pin[(ref, str(n))]

    def check(ref, numbers, names):
        observed = [label(ref, p) for p in numbers]
        expected = names.split() if isinstance(names, str) else list(names)
        assert observed == expected, (ref, observed, expected)

    check("J1", range(1, 7), "HK12 HRET UP_P UP_N MOT12 MRET")
    check("J2", range(1, 8), "MOT12 MRET V3 AUX_TX AUX_RX AUX_DIR AX_PERMIT")
    check("J3", range(1, 5), "LOOP_BIAS END_LOOP V3 KEY_IN")
    check("J14", range(1, 5), "LOCAL12 MRET SERVO5 MRET")
    check("J15", range(1, 3), "MOT12 BRAKE_LO")
    check("R34", (1, 2), "HRET MRET")
    check("U1", PICO_HEADER.values(), PICO_SIGNALS.values())
    check(
        "U1",
        (3, 8, 13, 18, 23, 28, 33, 36, 38, 39),
        "HRET HRET HRET HRET HRET HRET HRET V3 HRET VSYS",
    )
    check("U3", range(1, 9), "EXT_RX EXT_DIR EXT_DIR EXT_TX HRET UP_P UP_N V3")
    check("R1", (1, 2), "UP_P UP_N")
    check("U6", range(1, 7), "MOT_OK HRET V3 - MOT_DIV V3")
    check("U7", range(1, 7), "HK_OK HRET V3 - V3 V3")
    check("U8", range(1, 6), "- LOOP_RAW HRET LOOP_OK V3")
    check("U9", range(1, 6), "- KEY_RAW HRET KEY_CLOCK V3")
    check("U10", (1, 2, 3, 4, 5, 7, 14), "LATCH_CLEAR V3 KEY_CLOCK V3 CHAIN_OK HRET V3")
    check("K1", range(1, 6), "LOCAL12 MOT12 MOT12 BLEED12 RELAY_LO")
    check("Q1", range(1, 4), "RELAY_GATE MRET RELAY_LO")
    check("Q2", range(1, 4), "BRAKE_GATE MRET BRAKE_LO")
    check("D2", (1, 2), "MOT12 RELAY_LO")
    check("D3", (1, 2), "MOT12 BRAKE_LO")
    check("R35", (1, 2), "BLEED12 MRET")
    check("R36", (1, 2), "KEY_IN KEY_RAW")
    for i in range(2):
        ref = f"U{4 + i}"
        check(
            ref,
            (1, 2, 3, 12, 21, 22, 23, 24),
            "- HRET HRET HRET " + ("V3" if i else "HRET") + " SCL SDA V3",
        )
        check(ref, (*range(4, 12), *range(13, 21)), INPUTS[16 * i : 16 * i + 16])
    for i in range(4):
        lines = INPUTS[i * 8 : min(8 * i + 8, 29)]
        check(f"J{4 + i}", range(1, len(lines) + 3), ["V3", "HRET", *lines])
    for i, n in enumerate(INPUTS[:29]):
        check(f"RN{1 + i // 4}", (1 + i % 4, 8 - i % 4), [n, "HRET"])
    loops = ["END_LOOP LINK_Y", "LINK_Y LINK_Z", "LINK_Z LOOP_RAW"]
    for i, axis in enumerate("XYZ"):
        check(
            f"U{14 + i}",
            range(1, 17),
            f"MRET MRET MRET MRET {axis}_WAKE {axis}_WAKE {axis}_STEP {axis}_DIR MRET {axis}_FLT {axis}_A2 {axis}_A1 {axis}_B1 {axis}_B2 MRET MOT12",
        )
        check(
            f"J{8 + i}",
            range(1, 7),
            f"{axis}_A1 {axis}_A2 {axis}_B1 {axis}_B2 " + loops[i],
        )
        check(f"C{15 + i}", (1, 2), "MOT12 MRET")
    for i, tag in enumerate(["JAW", "CLIP", "GATE"]):
        check(f"J{11 + i}", (1, 2, 3), f"MRET SERVO5 {tag}_PWM")

    with (base / "bom.csv").open(newline="") as stream:
        parts = {r["Reference"]: r["Manufacturer part"] for r in csv.DictReader(stream)}
    assert parts["U4"] == parts["U5"] == "TCA9535PWR"
    assert all(parts[f"U{i}"] == "2133" for i in (14, 15, 16))
    assert parts["U1"] == "SC0917" and parts["U10"] == "SN74LVC74APWR"
    assert all(parts[f"U{i}"] == "SN74LVC08APWR" for i in (11, 12, 13))

    # Evaluate the IC pin truth functions on the routed signal names, then check
    # a continuously held reset key across an open/reclosed switch loop.
    gates = {
        label(ref, out): (label(ref, a), label(ref, b))
        for ref in ("U11", "U12", "U13")
        for a, b, out in GATES
        if label(ref, out) != "-"
    }

    def evaluate(q, loop, hk, vm, req):
        inputs = dict(
            HRET=False, V3=True, CHAIN_OK=q, LOOP_OK=loop, HK_OK=hk, MOT_OK=vm
        )
        for key in (
            "RUN_REQ",
            "AUX_REQ",
            "BRAKE_REQ",
            "X_REQ",
            "Y_REQ",
            "Z_REQ",
            "JAW_RAW",
            "CLIP_RAW",
            "GATE_RAW",
        ):
            inputs[key] = req

        def level(n):
            if n in inputs:
                return inputs[n]
            left, right = gates[n]
            return level(left) and level(right)

        return level

    for q in (False, True):
        for loop in (False, True):
            for hk in (False, True):
                for vm in (False, True):
                    for req in (False, True):
                        fn = evaluate(q, loop, hk, vm, req)
                        assert fn("LATCH_CLEAR") == bool(loop and hk)
                        for node in (
                            "AX_PERMIT",
                            "LOCAL_RUN",
                            "BRAKE_CTL",
                            "X_WAKE",
                            "Y_WAKE",
                            "Z_WAKE",
                            "JAW_PWM",
                            "CLIP_PWM",
                            "GATE_PWM",
                        ):
                            assert fn(node) == bool(q and vm and req), (
                                node,
                                q,
                                vm,
                                req,
                            )
    q = False
    last_key = False
    history = []
    for loop, hk, key in [
        (1, 1, 0),
        (1, 1, 1),
        (0, 1, 1),
        (1, 1, 1),
        (1, 1, 0),
        (1, 1, 1),
        (1, 0, 1),
    ]:
        if not evaluate(q, loop, hk, True, True)("LATCH_CLEAR"):
            q = False
        elif key and not last_key:
            q = True
        history.append(bool(q))
        last_key = key
    assert history == [False, True, False, False, False, True, False]

    hal = (base.parent / "rp2040/main.c").read_text()
    for name, pins in {
        "step": [10, 11, 12],
        "dir": [13, 14, 15],
        "wake": [21, 22, 26],
        "servo": [16, 17, 18],
    }.items():
        found = re.search(rf"\b{name}\[3\]\s*=\s*{{([^}}]+)}}", hal)
        assert found and list(map(int, found.group(1).split(","))) == pins, name
    for name, number in {
        "EXT_DE": 2,
        "AUX_DE": 3,
        "MOTION_OK": 6,
        "CHAIN_OK": 7,
        "RUN_REQUEST": 19,
        "BRAKE_RELEASE": 20,
        "AUX_REQUEST": 27,
    }.items():
        assert re.search(rf"\b{name}\s*=\s*{number}\b", hal), name
    assert (
        "uint8_t reg = 0x00" in hal
        and "reg = 6; reg <= 7" in hal
        and "read_inputs(0x20" in hal
        and "read_inputs(0x21" in hal
    )
    target = base.parent / "review/verification.json"
    import json

    assert (
        json.loads(target.read_text())["sha256"]["rp2040/main.c"]
        == hashlib.sha256(hal.encode()).hexdigest()
    )

    board = k.LoadBoard(str(base / "loader-carrier.kicad_pcb"))
    fp = {f.GetReference(): f for f in board.GetFootprints()}
    assert board.GetCopperLayerCount() == 4
    assert {z.GetNetname(): z.GetLayer() for z in board.Zones()} == {
        "/HRET": k.In1_Cu,
        "/MRET": k.In2_Cu,
    }
    assert all(z.IsFilled() for z in board.Zones())
    for i in (14, 15, 16):
        f = fp[f"U{i}"]
        for a, b, separation in [(1, 16, 12.70), (1, 8, 17.78)]:
            p = f.FindPadByNumber(str(a)).GetPosition()
            q = f.FindPadByNumber(str(b)).GetPosition()
            assert abs((p - q).EuclideanNorm() / 1e6 - separation) < 1e-5
    edges = [e for e in board.GetDrawings() if e.GetLayer() == k.Edge_Cuts]
    points = [p for e in edges for p in (e.GetStart(), e.GetEnd())]
    ox = min(p.x for p in points)
    oy = min(p.y for p in points)
    size = [
        round((max(p.x for p in points) - ox) / 1e6, 3),
        round((max(p.y for p in points) - oy) / 1e6, 3),
    ]
    assert size == [185, 110], size
    holes = [
        [
            round((fp[f"H{i}"].GetPosition().x - ox) / 1e6, 3),
            round((fp[f"H{i}"].GetPosition().y - oy) / 1e6, 3),
        ]
        for i in range(1, 5)
    ]
    widths = {}
    for track in board.GetTracks():
        if not isinstance(track, k.PCB_VIA):
            widths.setdefault(track.GetNetname().lstrip("/"), set()).add(
                round(track.GetWidth() / 1e6, 3)
            )
    for net in ("MOT12", "LOCAL12", "SERVO5"):
        assert widths[net] == {1.2}, (net, widths[net])
    return {
        "hardware_nets": len(set(pin.values()) - {"-"}),
        "board_mm": size,
        "layers": 4,
        "primary_return_planes": ["HRET", "MRET"],
        "mount_centres_mm": holes,
        "primary_motion_and_servo_positive_trace_width_mm": 1.2,
        "expander_input_pins": 32,
        "external_witness_inputs": 29,
        "on_board_driver_fault_inputs": 3,
        "guard_cases": 32,
        "local_reset_latch_trace": history,
        "physical_scope": "CAD, netlist truth checks, Pico mapping and socket centres. No powered, thermal, force, optical sensor or enclosure acceptance test.",
    }
