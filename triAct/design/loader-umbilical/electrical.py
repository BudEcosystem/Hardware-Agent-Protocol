"""Check the field lead against the three exported board netlists and source power budgets."""

import csv
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRIACT = HERE.parents[1]
HUB = TRIACT / "electronics/hub-controller"
LOADER = TRIACT / "loader/electronics"
AX09 = TRIACT / "electronics/axis-power-loader"


def rows(path):
    with path.open(newline="") as source:
        return list(csv.DictReader(source))


def nets(directory, connector):
    pins = [r for r in rows(directory / "connections.csv") if r["Reference"] == connector]
    return [r["Net"] for r in sorted(pins, key=lambda r: int(r["Pin"]))]


def run():
    sources = [d / "connections.csv" for d in (HUB, LOADER, AX09)]
    sources += [
        HUB / "bom.csv",
        LOADER / "bom.csv",
        AX09 / "harness.csv",
        AX09 / "review/verification.json",
    ]
    hub = nets(HUB, "J24")
    load = nets(LOADER, "J1")
    tile_motion = nets(AX09, "J1")
    loader_motion = nets(LOADER, "J2")
    assert hub == ["L_CTRL", "H_GND", "L_P", "L_N", "L_MOTION", "L_GND"]
    assert load == ["HK12", "HRET", "UP_P", "UP_N", "MOT12", "MRET"]
    assert loader_motion == ["MOT12", "MRET", "V3", "AUX_TX", "AUX_RX", "AUX_DIR", "AX_PERMIT"]
    assert tile_motion == ["MOT12", "MRET", "V3_PRI", "TXD", "RXD", "DIR_EN", "HARD_PERMIT"]
    assert nets(AX09, "J3") == load[:2]
    takeoff = rows(AX09 / "harness.csv")
    for n in range(1, 8):
        assert any(
            row["Origin"] == f"loader J2.{n}" and row["Destination"] == f"AX09 J1.{n}"
            for row in takeoff
        )
    for n in (1, 2):
        assert any(
            row["Destination"] == f"AX09 J3.{n}" and "port 3" in row["Origin"] for row in takeoff
        )
    for d, ref in ((HUB, "R44"), (LOADER, "R1")):
        assert next(r for r in rows(d / "bom.csv") if r["Reference"] == ref)["Value"] == "120R"
    pair_cores = [
        ["1 white"],
        ["1 brown"],
        ["2 green"],
        ["2 yellow"],
        ["3 grey", "4 blue"],
        ["3 pink", "4 red"],
    ]
    assert len(set(sum(pair_cores, []))) == 8
    # Max finished copper length, including the buried fan-out inside both plugs.
    copper_m = 1.60
    r_20 = 93 / 1000 * copper_m
    r_60 = r_20 * (1 + 0.00393 * (60 - 20))
    # Four mated contacts per loop: power + return at EACH end. This is a
    # commissioning allowance including the local solder joint, not a Binder claim.
    contacts = 4 * 0.010
    loops = {"housekeeping": 2 * r_60 + contacts, "motion": r_60 + contacts}
    current = json.loads((AX09 / "review/verification.json").read_text())["operating_points"]
    rails = {}
    r_conditions = {
        "housekeeping": (current["hub_HK_nominal_limit_A"], current["shared_HK_operating_A"]),
        "motion": (1.99, current["U1_motion_input_A_at_10_8V_0_50V_diode_80pct_plus_20mA"]),
    }
    for name, (fuse, model) in r_conditions.items():
        rails[name] = dict(
            source_nominal_limit_A=fuse,
            reference_current_A=model,
            loop_ohm_at_60C=loops[name],
            drop_at_limit_V=fuse * loops[name],
            drop_at_reference_V=model * loops[name],
            minimum_hub_socket_V_for_10p8V_at_loader_socket=10.8 + fuse * loops[name],
        )
    assert 2 * 0.22 < 0.75 and 1.99 < 5 and 0.60 * 1.99 < 1.65
    output = dict(
        schema="triact.loader-umbilical.electrical/1",
        board_and_harness_sha256={
            str(p.relative_to(TRIACT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources
        },
        terminal_nets=[
            {"pin": i + 1, "hub_J24": h, "field_pair_and_colour": p, "loader_J1": l}
            for i, (h, l, p) in enumerate(zip(hub, load, pair_cores))
        ],
        conditional_AX09_J1=list(zip(loader_motion, tile_motion)),
        AX09_J3=load[:2],
        finished_conductor_length_max_m=copper_m,
        per_conductor_ohm_60C=r_60,
        max_contact_plus_joint_ohm_acceptance_per_mated_contact=0.010,
        rails=rails,
        response_120ohm_to_100ohm_nominal=20 / 220,
        response_120ohm_to_85ohm_worst=35 / 205,
        domain="External panel-to-panel lead only. Normative cable temperature, contact resistance acceptance, branch sharing and actual simultaneous loads require physical measurement.",
    )
    dest = HERE / "review/electrical.json"
    dest.write_text(json.dumps(output, indent=2) + "\n")
    return output


if __name__ == "__main__":
    print(json.dumps(run()["rails"], indent=2))
