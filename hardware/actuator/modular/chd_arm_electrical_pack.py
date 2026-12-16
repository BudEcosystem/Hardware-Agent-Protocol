"""Publish reproducible purchasing, wiring and PCB fabrication files for the CHD arm workcell."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

M = Path(__file__).resolve().parent
ROOT = M.parents[2]
POST = M / "generated/post-mount"
HEAD = ROOT / "triAct/electronics/rotor-reader"
READER = M / "workcell/electronics"
FIRMWARE = ROOT / "triAct/rotor_reader/bridge"


def read_csv(p):
    with p.open() as f:
        return list(csv.DictReader(f))


def table(path, header, rows):
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def pcb(cli, src, name, out):
    board = out / name
    board.mkdir()
    for p in src.iterdir():
        if p.is_dir() and p.suffix == ".pretty":
            shutil.copytree(p, board / p.name)
        if p.is_file() and (
            p.suffix in (".kicad_sch", ".kicad_pcb", ".kicad_pro", ".kicad_sym")
            or p.name
            in (
                "bom.csv",
                "connections.csv",
                "connections.json",
                "fp-lib-table",
                "sym-lib-table",
            )
        ):
            shutil.copyfile(p, board / p.name)

    def run(*args):
        subprocess.run(
            [cli, *map(str, args)],
            cwd=board,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )

    sch = name + ".kicad_sch"
    brd = name + ".kicad_pcb"
    run("sch", "erc", "--exit-code-violations", "-o", "erc.rpt", sch)
    run(
        "pcb",
        "drc",
        "--schematic-parity",
        "--exit-code-violations",
        "-o",
        "drc.rpt",
        brd,
    )
    run("sch", "export", "netlist", "--format", "kicadxml", "-o", "netlist.xml", sch)
    run("pcb", "export", "ipcd356", "-o", name + ".d356", brd)
    run("sch", "export", "pdf", "-o", "schematic.pdf", sch)
    run(
        "pcb",
        "export",
        "pos",
        "--side",
        "both",
        "--units",
        "mm",
        "--format",
        "csv",
        "-o",
        "assembly-positions.csv",
        brd,
    )
    with TemporaryDirectory() as tmp:
        fab = Path(tmp)
        run(
            "pcb",
            "export",
            "gerbers",
            "--layers",
            "F.Cu,B.Cu,F.Mask,B.Mask,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,Edge.Cuts",
            "-o",
            fab,
            brd,
        )
        run(
            "pcb",
            "export",
            "drill",
            "--format",
            "excellon",
            "--excellon-units",
            "mm",
            "-o",
            fab,
            brd,
        )
        with ZipFile(board / (name + "-fabrication.zip"), "w", ZIP_DEFLATED) as z:
            for p in sorted(fab.iterdir()):
                z.write(p, p.name)
        with ZipFile(board / (name + "-fabrication.zip")) as z:
            assert z.testzip() is None
            for suffix in (".gtl", ".gbl", ".gts", ".gbs", ".gm1", ".drl"):
                assert any(n.endswith(suffix) for n in z.namelist()), (
                    name,
                    suffix,
                    z.namelist(),
                )
    # Fresh schematic netlist, with routed copper parity already checked above.
    root = ET.parse(board / "netlist.xml")
    return {
        (x.get("ref"), x.get("pin")): net.get("name").lstrip("/")
        for net in root.findall("./nets/net")
        for x in net.findall("node")
    }


def release(cli, dest):
    dest.mkdir(exist_ok=True)
    projects = [
        (READER, "reader-panel", 1),
        (HEAD, "rotor-head", 4),
        (HEAD / "carrier", "rotor-bridge", 4),
    ]
    refs = {}
    board_parts = []
    order = []
    for src, name, qty in projects:
        refs[name] = pcb(cli, src, name, dest)
        count = Counter()
        designators = {}
        for r in read_csv(src / "bom.csv"):
            part = r["MPN"]
            ref = r.get("Ref") or r["Reference"]
            if part == "Board lands":
                continue
            count[part] += 1
            designators.setdefault(part, []).append(ref)
        order.append(
            [
                name,
                qty,
                {"rotor-head": "0.60", "reader-panel": "1.60", "rotor-bridge": "1.60"}[
                    name
                ],
                2,
                name + "/" + name + "-fabrication.zip",
            ]
        )
        for mpn, n in count.items():
            board_parts.append([name, ",".join(designators[mpn]), mpn, n, qty, qty * n])
        # Only the sensor ICs, capacitors, GH connector and resistors go on the SMT machine.
        manual = {
            "reader-panel": {f"J{i}" for i in range(1, 9)},
            "rotor-head": {"J1"},
            "rotor-bridge": {"U1"},
        }[name]
        positions = read_csv(dest / name / "assembly-positions.csv")
        purchased = {
            ref for refs_for_part in designators.values() for ref in refs_for_part
        }
        assert {p["Ref"] for p in positions} == purchased | manual
        assert len(positions) == len(purchased | manual)
        smt = [p for p in positions if p["Ref"] not in manual]
        if smt:
            header = list(positions[0])
            table(
                dest / name / "smt-positions.csv",
                header,
                [[p[k] for k in header] for p in smt],
            )
    table(
        dest / "bare-board-order.csv",
        [
            "design",
            "quantity per four-knob microscope",
            "finished thickness mm",
            "copper layers",
            "fabricator ZIP",
            "base material",
            "nominal copper each side µm",
            "surface finish",
        ],
        [
            list(r)
            + [
                "FR-4",
                35,
                "ENIG"
                if r[0] == "rotor-head"
                else "Agree solderable finish with fabricator",
            ]
            for r in order
        ],
    )
    table(
        dest / "board-population-bom.csv",
        [
            "design",
            "reference designators",
            "manufacturer part number",
            "per board",
            "boards",
            "order qty before spares",
        ],
        board_parts,
    )
    from chd_arm_board_assembly import assemble_sheets

    verified_orders = assemble_sheets(dest, read_csv(dest / "bare-board-order.csv"), refs)
    table(
        dest / "pcb-fabrication-check.csv",
        ["design", "order quantity", "outline centerline width mm", "outline centerline height mm",
         "finished thickness mm", "copper layers", "copper each side µm",
         "surface finish order instruction", "fabricator ZIP SHA256"],
        verified_orders,
    )
    from reader_fab_clearance import check as check_drill_clearance

    dfm = dest / "pcb-manufacturing"
    check_drill_clearance(dest, dfm)
    shutil.copyfile(M / "reader_fab_clearance.py", dfm / "reader_fab_clearance.py")
    shutil.copyfile(M / "reader-fabrication.md", dfm / "README.md")
    # Compare physical IC and module pins with the reader firmware bus assignment.
    # Each continuity check uses pads on the same copper net, never across a pull-up.
    reader_paths = [
        ("3V3", "36", "3V3 OUT", ("1", "2", "15", "16"), "4"),
        ("RTN", "38", "GND", ("5", "6"), "2"),
        ("SDA0", "6", "GP4", ("10",), "3"),
        ("SCL0", "7", "GP5", ("12",), "1"),
        ("SDA1", "9", "GP6", ("9",), None),
        ("SCL1", "10", "GP7", ("11",), None),
    ]
    for signal, pico, _, sensor_pins, eeprom in reader_paths:
        assert refs["rotor-bridge"]["U1", pico] == signal
        assert all(refs["rotor-head"]["U1", pin] == signal for pin in sensor_pins)
        if eeprom is not None:
            assert refs["rotor-head"]["U2", eeprom] == signal
    for n, (signal, *_) in enumerate(reader_paths[2:], 1):
        assert refs["rotor-bridge"][f"R{n}", "1"] == "3V3"
        assert refs["rotor-bridge"][f"R{n}", "2"] == signal

    continuity = []
    wires = []
    for num, knob in enumerate(("FOCUS", "X", "Y", "LIGHT")):
        for pin, (sig, pico, function, sensor, eeprom) in enumerate(reader_paths, 1):
            jh = f"J{2 * num + 1}"
            jb = f"J{2 * num + 2}"
            k = str(pin)
            assert refs["rotor-head"]["J1", k] == refs["rotor-bridge"]["J1", k] == sig
            assert (
                refs["reader-panel"][jh, k]
                == refs["reader-panel"][jb, k]
                == knob + "_" + sig
            )
            head_pads = [f"U1.{terminal}" for terminal in sensor]
            if eeprom is not None:
                head_pads.append(f"U2.{eeprom}")
            for pad in head_pads:
                continuity.append(
                    [
                        knob,
                        sig,
                        f"U1.{pico}",
                        function,
                        f"{jb}.{pin}",
                        f"{jh}.{pin}",
                        f"J1.{pin}",
                        pad,
                        "",
                        "",
                        "",
                    ]
                )
            wires.append(
                [
                    knob,
                    sig,
                    "head J1." + k,
                    "PHR-6." + k,
                    jh + "." + k,
                    jb + "." + k,
                    "XHP-6." + k,
                    "GHR-06V-S." + k,
                    "bridge J1." + k,
                ]
            )
    table(
        dest / "reader-loom.csv",
        [
            "knob",
            "signal",
            "head solder land",
            "head plug cavity",
            "panel PH pin",
            "panel XH pin",
            "bridge cable XH cavity",
            "bridge cable GH cavity",
            "bridge header pin",
        ],
        wires,
    )
    table(
        dest / "reader-first-article.csv",
        [
            "dial",
            "net",
            "bridge Pico pad",
            "Pico function",
            "panel bridge pin",
            "panel head pin",
            "head solder land",
            "head IC pad",
            "measured ohms",
            "instrument ID",
            "operator / date",
        ],
        continuity,
    )
    table(
        dest / "reader-accessories.csv",
        ["item", "quantity", "selection"],
        [
            ["PHR-6", 4, "Six-way head lead housing at panel"],
            ["XHP-6", 4, "Six-way bridge lead housing at panel"],
            ["GHR-06V-S", 4, "Six-way bridge lead housing at carrier"],
            [
                "TSW-120-07-G-S",
                8,
                "Two straight 1 × 20 headers per SC0915 Pico. Solder both the module and carrier. Check pin 1 and USB clearance before soldering.",
            ],
            [
                "SPH-002T-P0.5S",
                24,
                "Candidate PH crimp for the head leads; 28 AWG, 0.90–1.00 mm selected insulation OD",
            ],
            [
                "SXH-002T-P0.6",
                24,
                "Candidate XH crimp for the panel end of each bridge loom; same wire selection",
            ],
            [
                "SSHL-002T-P0.2",
                24,
                "Candidate GH crimp for the carrier end; same wire selection. Confirm supplied wire OD and crimp pull force",
            ],
            [
                "six-conductor loom",
                8,
                "Four permanent-head to PH leads and four XH to GH leads; route and measure individually",
            ],
            ["USB data lead", 4, "Host to each populated RP2040 bridge"],
            [
                "host USB ports or powered hub",
                "4 device ports plus NLink",
                "Confirm sufficient current and data paths for all five devices and the camera separately",
            ],
            [
                "diametrically magnetized target and mounting fixture",
                4,
                "Qualify gap, field, angle and mechanical attachment on each microscope knob",
            ],
        ],
    )
    fw = dest / "reader-firmware"
    fw.mkdir()
    for name in [
        "README.md",
        "CMakeLists.txt",
        "bridge.c",
        "bridge.h",
        "native.c",
        "pico.c",
        "Makefile",
        "test_bridge.py",
    ]:
        shutil.copyfile(FIRMWARE / name, fw / name)
    binary = (FIRMWARE / "review/rotor-bridge-rp2040.bin").read_bytes()
    assert (
        sha256(binary).hexdigest()
        == "605afe315dfd08d30a4d9e50969d3df7ea69698a57f6454fc6fa98efed176418"
    )
    (fw / "rotor-bridge-rp2040.bin").write_bytes(binary)
    sys.path.insert(0, str(ROOT / "hardware/actuator/firmware/tools"))
    from bin2uf2 import encode

    uf2 = encode(binary)
    payload = b""
    for i in range(len(uf2) // 512):
        block = uf2[512 * i : 512 * (i + 1)]
        assert struct.unpack("<8I", block[:32]) == (
            0x0A324655,
            0x9E5D5157,
            0x2000,
            0x10000000 + 256 * i,
            256,
            i,
            len(uf2) // 512,
            0xE48BFF56,
        )
        assert struct.unpack("<I", block[-4:])[0] == 0x0AB16F30
        payload += block[32:288]
    assert payload == binary.ljust(len(payload), b"\xff")
    (fw / "rotor-bridge-rp2040.uf2").write_bytes(uf2)
    watchdog = POST / "chd-20/simulation/13000/engaged-stops/independent-watchdog"
    bench = dest / "optional-CHD20-bench"
    bench.mkdir()
    pcb(cli, watchdog / "electronics", "clock-guard", bench)
    for p in ["watchdog-review.pdf", "watchdog.bin", "timing.json"]:
        shutil.copyfile(watchdog / p, bench / p)
    for p in ["watchdog.v", "icebreaker.pcf", "bench.sv"]:
        shutil.copyfile(M / "workcell/fieldbus/chd_watchdog" / p, bench / p)
    shutil.copyfile(
        watchdog / "electronics/footprint-license.txt",
        bench / "clock-guard/footprint-license.txt",
    )
    from chd_arm_electrical_diagram import draw, draw_interconnect

    draw(dest / "electrical-architecture.pdf")
    orderrows = read_csv(POST / "chd-20/metrology/nmotion-host/installation-bom.csv")
    items = [
        [
            "Purchased joint with integrated drive",
            "4 × NA-CHD-20-100",
            "6 × NA-CHD-25-100",
            "Motor, drive, gearbox, encoders and thermistor are supplied as one module.",
        ]
    ]
    items += [
        [
            r["Item"],
            r["Four-axis quantity"],
            r["Six-axis quantity"],
            r["Selection and evidence needed"],
        ]
        for r in orderrows
    ]
    items += [
        ["Host computer", "1", "1", "USB host running HMS and matching CHD transport"],
        [
            "Cabinet and protective bonding",
            "1 set",
            "1 set",
            "Select enclosure, entries, shielding, bonding and thermal management for the installation",
        ],
        [
            "Regenerated energy sink",
            "1 assessed system",
            "1 assessed system",
            "Choose compatible absorbing supply or vendor-approved chopper and load after measured return-energy and duty profile",
        ],
    ]
    table(
        dest / "arm-electrical-bom.csv",
        ["function", "four-axis qty", "six-axis qty", "selection"],
        items,
    )
    for n in (4, 6):
        rows = []
        for axis in range(1, n + 1):
            j = f"J{axis}"
            pos = str(2 * axis - 1)
            neg = str(2 * axis)
            rows += [
                [
                    f"P{axis}+",
                    "48 V DC",
                    "protected feed " + str(axis),
                    "terminal " + pos,
                    j + " DC+",
                    "site-selected DC protection, cable and drive-side mate",
                ],
                [
                    f"P{axis}-",
                    "DC return",
                    "return " + str(axis),
                    "terminal " + neg,
                    j + " DC return",
                    "pair with its own branch feed",
                ],
            ]
            upstream = "NLink" if axis == 1 else f"J{axis - 1} trunk station"
            for signal in ("CAN_H", "CAN_L"):
                rows.append(
                    [
                        f"C{axis} " + signal,
                        signal,
                        upstream,
                        "trunk segment " + str(axis),
                        j + " trunk station",
                        "logical network; supplier to confirm pin numbers and physical pass-through",
                    ]
                )
        table(
            dest / f"{n}-axis-logical-wiring.csv",
            ["wire reference", "function", "from", "path", "to", "scope"],
            rows,
        )
    tray4 = next((POST / "chd-20").rglob("cabinet-terminals/wire-schedule.csv")).parent
    out4 = dest / "four-axis-terminal-tray"
    out4.mkdir()
    for name in (
        "terminal-tray.step",
        "tray-blank.dxf",
        "terminal-tray.png",
        "bom.csv",
        "wire-schedule.csv",
        "continuity-observations.csv",
        "cad-check.json",
    ):
        shutil.copyfile(tray4 / name, out4 / name)
    for row in read_csv(out4 / "wire-schedule.csv"):
        terminal = int(row["terminal"])
        assert row["branch"] == f"J{(terminal + 1) // 2}"
        assert row["polarity"] == ("feed" if terminal % 2 else "return")
    assert {int(r["terminal"]) for r in read_csv(out4 / "wire-schedule.csv")} == set(
        range(1, 9)
    )
    tray = dest / "six-axis-terminal-tray"
    tray.mkdir()
    for name in (
        "backplate.dxf",
        "six-axis-terminal-tray.step",
        "tray-layout.pdf",
        "tray-bom.csv",
        "x1-wiring.csv",
        "isolated-continuity.csv",
        "geometry-check.json",
    ):
        shutil.copyfile(POST / "chd-25/terminal-tray" / name, tray / name)
    logical = {
        r["wire reference"]: r
        for r in read_csv(dest / "6-axis-logical-wiring.csv")
        if r["function"] in ("48 V DC", "DC return")
    }
    x1 = read_csv(tray / "x1-wiring.csv")
    draw_interconnect(
        tray / "six-axis-interconnect.pdf",
        x1,
        read_csv(dest / "6-axis-logical-wiring.csv"),
    )
    assert len(x1) == len(logical) == 12
    assert {r["wire reference"] for r in x1} == set(logical)
    for num, r in enumerate(x1, 1):
        connection = logical[r["wire reference"]]
        assert (
            r["terminal"] == f"X1-{num:02d}" and connection["path"] == f"terminal {num}"
        )
        assert (r["panel side"], r["arm side"]) == (
            connection["from"],
            connection["to"],
        )
    expected = {
        (a, b): "continuity" if a == b else "open" for a in logical for b in logical
    }
    records = read_csv(tray / "isolated-continuity.csv")
    assert len(records) == 144 and all(not r["observed"] for r in records)
    assert {
        (r["disconnected panel lead"], r["disconnected arm lead"]): r["expected"]
        for r in records
    } == expected
    shutil.copyfile(
        M / "workcell/fieldbus/nmotion_feedback.py", dest / "nmotion_feedback.py"
    )
    drive_checkout = dest / "drive-power-checkout"
    shutil.copytree(POST / "drive-power-checkout", drive_checkout)
    for source in (M / "workcell/fieldbus/nmotion_bench").iterdir():
        if source.suffix in {".py", ".md", ".json", ".csv"}:
            shutil.copyfile(source, drive_checkout / source.name)
    harness = dest / "harness-study"
    harness.mkdir()
    for name in (
        "harness-review.pdf",
        "branch-drop-screen.csv",
        "span-schedule.csv",
        "fit-study-bom.csv",
        "clamp-arrangement.csv",
    ):
        shutil.copyfile(POST / "chd-25/power-dress" / name, harness / name)
    current = harness / "rounded-routes"
    current.mkdir()
    for name in (
        "routed-harness-review.pdf",
        "free-branch-drop.csv",
        "span-arrangement.csv",
        "bank-arrangement.csv",
        "park-bend-coordinates.csv",
    ):
        shutil.copyfile(
            POST / "chd-25/power-dress/rounded-routes" / name, current / name
        )
    can = POST / "chd-25/power-dress/can-grip-trial"
    shutil.copytree(
        can, harness / can.name, ignore=shutil.ignore_patterns("motion-selected")
    )
    motion = can / "motion-selected"
    published = harness / can.name / "motion-selected"
    published.mkdir()
    for document in (
        "six-axis-can-build.pdf",
        "free-span-arrangement.csv",
        "park-bend-coordinates.csv",
        "six-axis-workcell-bom.csv",
        "span-cad.json",
        "span-critical-cad.json",
        "span-replay.json",
        "combined-static-loads.json",
        "self-clearance.json",
        "live-campaign.json",
        "first-article-measurements.csv",
        "free-length-sensitivity.json",
    ):
        shutil.copyfile(motion / document, published / document)
    fixture = dest / "reader-target-fixture"
    shutil.copytree(POST / "reader-target-fixture", fixture,
                    ignore=shutil.ignore_patterns("*.blend1"))
    checkout = fixture / "checkout-sources"
    checkout.mkdir()
    for source in (*sorted(M.glob("chd_reader_target_*.py")), M / "chd-reader-target-fixture.md", M / "chd-reader-target-bom.csv", M / "chd-reader-target-native.md"):
        shutil.copyfile(source, checkout / source.name)
    for source in (ROOT / "triAct/rotor_reader/fixture.py", M / "workcell/plant.py", M / "joint_mount_chd25_four_knob_trial.py", M / "joint_mount_chd25_four_knob_review.py"):
        target = checkout / source.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    reader_trial = dest / "parked-reader-trial"
    reader_trial.mkdir()
    for name in ("README.md", "comparison.json", "bench-target-retention.csv", "park-reader-results.pdf"):
        shutil.copyfile(motion / "park-reader" / name, reader_trial / name)
    stats = json.loads((can / "fit.json").read_bytes())
    checked = json.loads((can / "exit-replay.json").read_bytes())
    cfg = json.loads((can / "focus-fit.json").read_bytes())
    grips = json.loads((can / "grip-replay.json").read_bytes())
    assert (
        checked["focus_configuration_sha256"]
        == sha256((can / "focus-fit.json").read_bytes()).hexdigest()
    )
    assert checked["source_sha256"] == grips["source_replay_sha256"]
    assert checked["samples"] == sum(
        checked[k]
        for k in ("confirmed_no_cable_hit", "confirmed_cable_hit", "inconclusive")
    )
    assert len(cfg["bends"]) == 10 and len(grips["placements"]) == 6
    gap = min(r["min_dc_gap_lower_mm"] for r in grips["placements"])
    (
        harness / can.name / "README.md"
    ).write_text(f"""# Earlier six-axis CAN grip and cable-exit trial

The complete five-span revision is in [the current six-axis build drawing](motion-selected/six-axis-can-build.pdf). The comparison below records the rejected starting layout.

The 9.5 mm CFROBOT8.PLUS.022 CAN cable intersects the original power grip's metal by {stats["previous_metal_interference_mm3"]:.2f} mm³. The single-channel coupon places its center 26 mm farther outboard, at 90 mm from the stator axis. Its 12 mm metal opening gives {stats["new_metal_clearance_mm"]:.2f} mm nominal radial clearance. The two elastomer halves form a 9.30 mm free bore. Check actual jacket diameter, slip force, jacket deformation, signal integrity and liner retention on the bench. The STEP includes a nominal jacket gauge. The STL is a dimensional fit print. The 12 grip parts weigh an estimated {stats["nominal_grip_mass_kg"]:.3f} kg per station, using modeled volumes and assumed material densities.

The study uses a 100 mm centerline bend radius. With a 9.5 mm jacket this gives a 95.25 mm inside bend radius. The manufacturer lists a dynamic minimum of ten cable diameters. The SKU-specific data sheet gives 120 ±12 ohms nominal wave impedance at 0.425–1 MHz. Confirm the delivered cable revision, conductor configuration, termination, shielding and working parameters before harness manufacture. [igus product table](https://www.igus.eu/flexible-cable/news/cfrobot8-plus-with-360-degree-torsion) · [Manufacturer data sheet](https://igus.widen.net/s/ncjlfdgqnw/de_datenblatt_chainflex_cfrobot8.plus)

## Installation checks

Use [the isolated grip STEP](single-can-grip.step) and [its BOM](coupon-bom.csv) to build one coupon. The [six-station overlay](six-grips-and-ten-exits-overlay.step) shares the seated-focus coordinate system of the full arm. Load both STEP files at their original origins. This is a routing experiment. The installed workcell BOM counts the DC configuration. Six experimental grips, their cable mass and dynamic loads require a separate installed-load review.

* Across {grips["samples"]:,} samples ({grips["unique_poses"]:,} distinct poses), the six grip envelopes cleared all 15 DC spans by at least {gap:.2f} mm in the model. [Placements and closest poses](grip-replay.json)
* At seated focus, the ten modeled cable exits and six grips have {len(cfg["intersections_mm3"])} positive-volume interference pairs in the native CAD check against the installed workcell and one another. The search varied each bend's direction about its grip axis. [Exact parts, volumes and bend angles](focus-fit.json)
* Across {checked["samples"]:,} samples of five microscope missions, {checked["confirmed_no_cable_hit"]:,} samples cleared the tested cable pairs, {checked["confirmed_cable_hit"]:,} had confirmed jacket interference and {checked["inconclusive"]:,} were inconclusive. The limiting pair was {" and ".join(checked["limiting_sample"]["pair"])}. The test used ten rigid exit arcs, the existing 15 moving DC spans, segment-to-segment distance and a bound on chord approximation. [Motion check](exit-replay.json)

Resolve the limiting poses before choosing the intermediate flexible spans and connector tails. Then measure the complete loom on the physical arm for reach, clearance, flex strain, temperature and cable force. The DC-only installed CAD, torque results and microscope mission records cover a different mass and harness configuration.
""")
    retention = dest / "output-retention"
    shutil.copytree(POST / "chd-25/output-retention", retention)
    shutil.copyfile(M / "chd-drive-interface.csv", dest / "drive-interface.csv")
    shutil.copytree(motion / "park-cable-bench", published / "park-cable-bench")
    shutil.copyfile(M / "chd-arm-build-status.csv", dest / "arm-build-status.csv")
    for name in (
        "joint_mount_chd25_can_grip.py",
        "joint_mount_chd25_can_replay.py",
        "joint_mount_chd25_can_installed.py",
        "joint_mount_chd25_can_bends.py",
    ):
        shutil.copyfile(M / name, harness / can.name / name)
    fw_doc = (fw / "README.md").read_text()
    fw_doc = fw_doc.replace(
        "../../../hardware/actuator/modular/workcell/electronics/README.md#reader-harness-timing-budget",
        "../README.md#powered-reader-measurements",
    ).replace("review/rotor-bridge-rp2040.bin", "rotor-bridge-rp2040.bin")
    (fw / "README.md").write_text(fw_doc)
    scope_rows = []
    for dial in ("FOCUS", "X", "Y", "LIGHT"):
        for signal in ("SDA0", "SCL0", "SDA1", "SCL1"):
            scope_rows.append(
                [dial, signal, 100, 120, "0.4", "", "", "", "", "", "", ""]
            )
    table(
        dest / "reader-powered-first-article.csv",
        [
            "dial",
            "head line",
            "nominal clock kHz",
            "design rise target ns maximum",
            "low level V maximum",
            "measured 30-70% rise ns",
            "measured low V",
            "head supply V",
            "probe capacitance pF",
            "instrument ID",
            "drive state / acquisition condition",
            "scope trace file",
        ],
        scope_rows,
    )
    shutil.copyfile(READER / "reader-timing.json", dest / "reader-timing.json")
    from workcell.reader_bridge_fit.inputs import inputs as bridge_inputs

    fit = POST / "reader-bridge-fit"
    if bridge_inputs(dest) != json.loads((fit / "manufacturing-inputs.json").read_bytes()):
        raise ValueError("Reader wiring or placement changed. Rebuild the bridge assembly and gauge.")
    shutil.copytree(fit, dest / "reader-bridge-fit")
    (dest / "README.md").write_text((M / "chd-arm-electrical.md").read_text())
    import re

    for n in ["reader-panel", "rotor-head", "rotor-bridge"]:
        d = (dest / n / "drc.rpt").read_text()
        assert all(
            f"Found 0 {s}" in d
            for s in ["DRC violations", "unconnected pads", "Footprint errors"]
        )
        assert re.search(r"Errors 0\s+Warnings 0", (dest / n / "erc.rpt").read_text())
    return dest


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--kicad-cli", default="kicad-cli")
    args = ap.parse_args()
    # Regenerate in a fresh sibling and atomically publish the finished ZIP.
    with TemporaryDirectory(dir=POST) as tmp:
        original = POST
        # Input reports and board sources stay rooted in the checkout.
        dest = original / "electrical-build"
        directory = Path(tmp)
        # Use the temporary destination for each new set of generated files.
        generated = release(args.kicad_cli, directory / "electrical-build")
        archive = directory / "TriAct-arm-electrical.zip"
        files = sorted(
            p
            for p in generated.rglob("*")
            if p.is_file() and p.name != "SHA256SUMS.txt"
        )
        (generated / "SHA256SUMS.txt").write_text(
            "".join(
                sha256(p.read_bytes()).hexdigest()
                + "  "
                + p.relative_to(generated).as_posix()
                + "\n"
                for p in files
            )
        )
        with ZipFile(archive, "w", ZIP_DEFLATED) as z:
            for p in [*files, generated / "SHA256SUMS.txt"]:
                z.write(p, p.relative_to(generated))
        with ZipFile(archive) as z:
            assert z.testzip() is None
            for p in files:
                assert z.read(p.relative_to(generated).as_posix()) == p.read_bytes()
        archive.replace(original / "review" / archive.name)
        for p in generated.rglob("*"):
            if p.is_file():
                target = dest / p.relative_to(generated)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, target)
