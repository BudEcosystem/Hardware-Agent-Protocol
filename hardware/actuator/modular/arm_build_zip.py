"""Build and verify the four- and six-axis first-article hardware handoff ZIP."""

from pathlib import Path
import csv
import hashlib
import io
import json
import shutil
import sys
import tempfile
import zipfile
import cadquery as cq
from chd_arm_runtime_pack import unpack_qualified_bundle

m = Path(__file__).resolve().parent
g = m / "generated"
p = g / "post-mount"
r = p / "review"
a = p / "chd-20"
b = p / "chd-25"
d = next(a.rglob("installed-hardware/installed-bom.csv")).parent
cable, guide, cab, root, spans, clamp = d.parents[:6]
tray = guide / "cabinet-terminals"
pcb = m / "workcell/electronics"
tool = m / "workcell/direct_access"
out = (
    Path(sys.argv[1]) if len(sys.argv) > 1 else r / "TriAct-arm-build-4-and-6-axis.zip"
)
stage = Path(tempfile.mkdtemp(prefix="hms-arm-build-"))


def copy(src, dest, names):
    folder = stage / dest
    folder.mkdir(parents=True, exist_ok=True)
    for n in names.split():
        shutil.copyfile(src / n, folder / n)


def write(path, string):
    f = stage / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(string)


def table(path, rows):
    f = stage / path
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("w") as s:
        w = csv.writer(s)
        w.writerows(rows)


def part_file(source, body, dest):
    shapes = {
        n.split("/")[-1]: s.moved(loc) for s, n, loc, _ in cq.Assembly.load(str(source))
    }
    shape = shapes[body]
    assert len(shape.Solids()) == 1
    f = stage / "shared/individual-parts" / dest
    f.parent.mkdir(parents=True, exist_ok=True)
    cq.exporters.export(shape, str(f))
    check = cq.importers.importStep(str(f)).val()
    assert len(check.Solids()) == 1 and abs(check.Volume() - shape.Volume()) < 1e-5
    assert (check.Center() - shape.Center()).Length < 1e-7


for src, part, n in [
    (b / "joint.step", "rear-plate", "rear-plate"),
    (b / "joint.step", "post-1", "male-ended-post"),
    (b / "joint.step", "joint-key", "locating-pin"),
    (g / "elbow.step", "elbow", "elbow-body"),
    (g / "link.step", "link", "link-body"),
]:
    part_file(src, part, n + ".step")
copy(g, "shared/drawings", "interface-inspection.pdf")
copy(p, "shared/drawings", "mount-inspection.pdf")
copy(g / "seam-service", "shared/drawings", "service-clearance.pdf")
copy(g, "shared/primitive-assemblies", "link.step elbow.step")
copy(
    g / "flange-coupons",
    "shared/fit-coupons",
    "input-face.step output-face.step diamond-pin.step",
)
copy(r, "design-review", "chd-microscope-design.pdf current-bom.xlsx pcb-atlas.pdf")
fit = stage / "fit-prints"
fit.mkdir()
with zipfile.ZipFile(r / "print-fit-parts.zip") as z:
    z.extractall(fit)
assert len(list(fit.rglob("*.stl"))) == 39
q = "4-axis-CHD20"
copy(
    d,
    q + "/assembly",
    "installed-arm.step installed-arm.blend installed-arm.png pickup-exploded.png pickup-fasteners.png arrangement.json primitive-order.csv",
)
copy(d, q + "/purchasing", "installed-bom.csv branch-cuts.csv cad-crosswalk.csv")
copy(
    d,
    q + "/inspection",
    "pickup-measurements-template.csv pickup-loads.json pickup-seat.json pickup-properties.json foundation-sweep.json assembly-audit.json",
)
copy(
    a,
    q + "/rotary-joint",
    "joint.step stator-carrier.step rotor-adapter.step joint-review.pdf assembled.png exploded.png bench-spec.md",
)
copy(
    a / "foundation",
    q + "/foundation",
    "scalloped-foot.step support-plate.step root-installation.step installation-bom.csv mounting-review.pdf dynamic-mount-review.pdf",
)
copy(
    tool / "mechanical", q + "/pickup-tool", "pickup.step pickup.stl pickup-layout.pdf"
)
copy(
    clamp,
    q + "/cable-clamps",
    "bridge.step post-cap.step jacket-cap.step clamp-inspection.pdf exploded-clamp.png",
)
copy(
    cable,
    q + "/harness",
    "liner.step end-cheek.step spacer.step opposite-cheek.step clamp-clock.csv installation-drawing.pdf torque-bench.csv",
)
copy(guide, q + "/harness", "bracket.step")
copy(root, q + "/harness", "bend-gauge.svg three-channel-bend-gauge.step")
copy(cab, q + "/panel-entry", "panel.step carrier.step carrier.svg")
copy(
    tray,
    q + "/terminal-tray",
    "wire-schedule.csv tray-blank.dxf terminal-tray.step terminal-tray.png continuity-observations.csv",
)
copy(
    a / "metrology/nmotion-host",
    q + "/control",
    "interface-review.pdf installation-bom.csv",
)
copy(a / "metrology/dc-bus/terminals", q + "/control", "bench-worksheet.csv")
copy(
    cable / "electrothermal",
    q + "/control",
    "bench.csv branch-sensitivity.csv thermal-sensitivity.csv",
)
copy(
    pcb,
    q + "/reader-pcb",
    "reader-panel.kicad_sch reader-panel.kicad_pcb reader-panel.kicad_pro Reader.kicad_sym sym-lib-table fp-lib-table bom.csv connections.json erc.rpt drc.rpt",
)
for sub in ["Reader.pretty", "fab"]:
    shutil.copytree(pcb / sub, stage / q / "reader-pcb" / sub)
copy(
    r,
    q + "/reader-pcb",
    "reader-schematic.pdf reader-routing.pdf reader-panel.png reader-bottom.png",
)
# Retain the exact input tables referenced by the installed BOM with a short index.
sources = {}
for row in csv.DictReader((d / "installed-bom.csv").open()):
    for ref in row["source"].split("; "):
        rel = ref.split(" # ")[0]
        f = m / rel
        if rel in sources:
            continue
        if f == d / "installed-arm.step":
            path = q + "/assembly/installed-arm.step"
        elif f == pcb / "reader-panel.kicad_pcb":
            path = q + "/reader-pcb/" + f.name
        else:
            path = q + "/purchasing/source-tables/" + f.parent.name + "-" + f.name
            assert not (stage / path).exists()
            (stage / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, stage / path)
        sources[rel] = path
table(
    q + "/purchasing/source-index.csv",
    [["BOM source as written", "path from ZIP root"], *sources.items()],
)
q6 = "6-axis-CHD25"
copy(
    b,
    q6 + "/first-bench/assembly",
    "six-axis.step arm.blend chd25-arm.png chd25-exploded.png six-axis.json",
)
copy(b, q6 + "/first-bench/purchasing", "six-axis-bom.csv bom.csv")
copy(
    b,
    q6 + "/rotary-joint",
    "joint.step stator-carrier.step rotor-adapter.step design-review.pdf",
)
pickup = b / "pickup"
copy(
    pickup,
    q6 + "/microscope-pickup",
    "six-axis-with-pickup.step six-axis-with-pickup.blend six-axis-with-pickup.png six-axis-pickup-bom.csv assembly.json pickup-fit.json precision.json socket-compliance.json station-screen.json rack-trial.json guided-approach.json guided-step-fit.json overhead-guide-layout.step six-axis-seated-focus.step six-axis-seated-focus.blend six-axis-seated-focus.png seated-focus-placement.json README.md",
)
copy(
    tool / "mechanical",
    q6 + "/microscope-pickup",
    "pickup.step pickup.stl pickup-layout.pdf",
)
copy(
    p / "positioning/station-guide",
    q6 + "/microscope-pickup/guide",
    "guide-design.pdf bom.csv station-post.step liner.step yoke.step diamond-dowel.step",
)
focus_evidence = pickup / "focus-benchmark"
focus_archive = q6 + "/microscope-pickup/focus-benchmark"
shutil.copytree(focus_evidence, stage / focus_archive)
copy(
    m,
    focus_archive + "/checkout-scripts",
    "joint_mount_chd25_focus_trial.py joint_mount_chd25_focus_review.py test_joint_mount_chd25_focus_trial.py",
)
copy(
    m / "workcell/dataset/recorded-bead",
    focus_archive + "/bead-source",
    "README.md LICENSE source.json volume.npz",
)
mission_archive = q6 + "/microscope-pickup/four-knob-mission"
shutil.copytree(pickup / "four-knob-mission", stage / mission_archive)
copy(
    m, mission_archive + "/checkout-scripts",
    "joint_mount_chd25_four_knob_trial.py joint_mount_chd25_four_knob_review.py joint_mount_chd25_indexed_arbors.py joint_mount_chd25_guided_scene.py joint_mount_chd25_guided_render.py",
)
for field_name in ("reverse-focus", "dim"):
    copy(
        m / "workcell/dataset/recorded-bead" / field_name,
        mission_archive + "/bead-source/" + field_name,
        "source.json volume.npz",
    )
copy(d, q6 + "/microscope-pickup", "pickup-measurements-template.csv")
with zipfile.ZipFile(r / "TriAct-arm-electrical.zip") as electrical:
    assert electrical.testzip() is None
    electrical.extractall(stage / "electrical")
power_dress = q6 + "/microscope-pickup/dc-harness-fit-study"
shutil.copytree(b / "power-dress",stage / power_dress)
copy(m, power_dress + "/checkout-scripts",
     "joint_mount_chd25_power_spans.py joint_mount_chd25_power_motion.py joint_mount_chd25_power_adjust.py joint_mount_chd25_power_review.py joint_mount_chd25_power_wrist.py joint_mount_chd25_power_cad.py joint_mount_chd25_power_render.py joint_mount_chd25_power_drawing.py joint_mount_chd25_power_trial.py")
rounded = power_dress + "/rounded-routes"
for source in sorted(m.glob("joint_mount_chd25_fillet_*")):
    if source.suffix in (".cpp",".py"):
        copy(m,rounded+"/checkout-scripts",source.name)
copy(m,rounded+"/checkout-scripts","test_joint_mount_chd25_fillet_route.py chd25-rounded-handoff.txt")
copy(tool/"mechanical",q6+"/microscope-pickup/guide","arbor.step bush.step clamp-envelope.step")
copy(b/"power-dress/rounded-routes","fit-prints","R48-bench-former.stl")
motion_route=b/"power-dress/can-grip-trial/motion-selected"
can_folder=power_dress+"/can-grip-trial/motion-selected"
copy(motion_route,"fit-prints","R100-bench-former.stl")
copy(motion_route.parent,"fit-prints","single-can-liner-free-fit.stl")
copy(m, can_folder + "/checkout-scripts", "chd25-can-park-bench.md")
for source in sorted(m.glob("joint_mount_chd25_can_*.py")):
    copy(m,can_folder+"/checkout-scripts",source.name)
copy(m,can_folder+"/checkout-scripts","chd25-can-arrangement.md test_joint_mount_chd25_can_spans.py test_joint_mount_chd25_parked_readers.py chd25-park-reader-trial.md joint_mount_chd25_four_knob_trial.py joint_mount_chd25_four_knob_review.py")
assert len(list(fit.rglob("*.stl"))) == 42
with (fit/"README.txt").open("a") as f:
    f.write("\nR48-bench-former.stl is the six-axis moving DC harness layout gauge. See the rounded harness drawing for its contact radius and dimensional inspection.\n")
foundation = b / "foundation"
copy(
    foundation,
    q6 + "/first-bench/foundation",
    "six-axis-on-base.step six-axis-on-base.blend six-axis-on-base.png six-axis-bench-mount.pdf support-plate-mm.dxf six-axis-mounted-bom.csv bench-survey.csv README.md cad-fit.json reactions.json clearance.json",
)
copy(
    a / "foundation",
    q6 + "/first-bench/foundation",
    "scalloped-foot.step support-plate.step",
)
copy(
    b,
    q6 + "/inspection",
    "joint-fit.json mate-readback.json clamp-faces.json preload.csv loads-150.json loads.json precision.json stator-carrier-fea.json rotor-adapter-fea.json",
)
copy(
    b / "reclocked",
    q6 + "/alternate-long-reach",
    "six-axis.step arm.blend chd25-reclocked.png chd25-reclocked-exploded.png six-axis-bom.csv precision.json loads-150.json",
)
copy(b, q6 + "/alternate-long-reach", "selected-clocks.json route-audit.json")
for layout, dest in [
    (b / "six-axis.json", "first-bench/assembly"),
    (b / "selected-clocks.json", "alternate-long-reach"),
]:
    mods = json.loads(layout.read_bytes())["modules"]
    table(
        q6 + "/" + dest + "/primitive-order.csv",
        [
            [
                "station from base",
                "primitive",
                "incoming quarter turns",
                "incoming clock degrees",
                "drive",
            ],
            *[
                (
                    i,
                    typ,
                    clock,
                    90 * clock,
                    ("J" + str((i + 1) // 2)) if typ == "joint" else "",
                )
                for i, (typ, clock) in enumerate(mods, 1)
            ],
        ],
    )
write(
    "START-HERE.md",
    """# TriAct arm builder pack

Open `electrical/drive-power-checkout/README.md` for the restrained-joint power checkout and independent terminal measurements. Open `electrical/reader-bridge-fit/bridge-assembly.pdf` for the populated microscope bridge, the printable Pico orientation gauge and the 24 loom probe paths. Use `electrical/pcb-manufacturing/README.md` to inspect the reader fabrication plots and the revised 11-via sensor head. Open `electrical/arm-build-status.csv` for selection and physical build status on both variants. Use `electrical/pcb-assembly.pdf` for the three reader board pad maps and part numbers. The six-axis CAN trial data and STEP overlay are under `electrical/harness-study/can-grip-trial`. Open `electrical/README.md` for the arm electrical BOM, functional diagram, wiring, and the PCB fabrication and firmware pack. Quantities in `electrical` apply once per workcell. The reader-panel under the four-axis folder is the same board.

Choose one build column. Both use the TA90-A indexed face. The size-specific carrier and rotor adapter belong with their corresponding motor.

| | Four-axis microscope | Six-axis bench |
|---|---|---|
| Order for one moving chain | 4 × NA-CHD-20-100, 5 elbows, 2 straight links | 6 × NA-CHD-25-100, 5 elbows |
| Assembly and render | `4-axis-CHD20/assembly` | `6-axis-CHD25/first-bench/assembly` |
| Purchase list | `4-axis-CHD20/purchasing/installed-bom.csv` | `6-axis-CHD25/first-bench/foundation/six-axis-mounted-bom.csv` |
| Layout to build | `assembly/primitive-order.csv` under the four-axis folder | `first-bench/assembly/primitive-order.csv` under the six-axis folder |
| Integration maturity | Foundation, pickup, four power branches and terminal tray modeled. Local supply, protection, CAN mating and holding hardware require selection. | Moving chain, keyed base and twelve-position cabinet feed-through tray modeled. Insertion studied under load at four guided stations. Frame, anchors, physical contact, cable dress, power, protection, CAN and retention require installation engineering. |

Start the combined DC and CAN harness build review in `6-axis-CHD25/microscope-pickup/dc-harness-fit-study/can-grip-trial/motion-selected`. Open `six-axis-can-build.pdf`, `six-axis-dc-can.step` or the editable Blender file, and the 96-line `six-axis-workcell-bom.csv`. The occurrence table maps all 558 solids. Use `free-span-arrangement.csv` and `park-bend-coordinates.csv` for the moving sections.

Start the earlier DC-only build review in `6-axis-CHD25/microscope-pickup/dc-harness-fit-study/rounded-routes`. Open `routed-harness-review.pdf`, `installed-selection-fit.step` or its Blender scene, and `six-axis-workcell-bom.csv`. The 90-line workcell BOM reconciles all 481 installed solids and also records cabinet, reader and site requirements. Use `step-to-bom.csv` for the exact occurrence mapping. See `READ-FIRST.txt` for physical work outstanding.

The six-axis microscope pickup has its own assembly STEP, Blender file and consolidated tool-inclusive BOM under `6-axis-CHD25/microscope-pickup`. Use this BOM in place of the mounted bare-arm BOM when fitting the socket. The same folder contains the 370-solid seated-focus workcell, guide drawing and BOM, and simulated insertion and rotary free-play results. Open the focus-benchmark folder for the focus-only comparison of two live models. The four-knob-mission folder includes the indexed fixture, shaft registration drawing and multi-control camera trials. The older cubic harness fit under `dc-harness-fit-study` records the original interference. Use the current rounded route for the next physical sample.

## Build a different primitive arrangement

Open `primitive-builder/README.md` to rebuild a structural STEP, editable Blender joint hierarchy and purchasing BOM from the supplied primitive stock. Recipes include the standard arrangements and a mixed three-axis example with a made-to-length link. `primitive-builder/primitive-arrangements.pdf` shows the three primitives and four assembled layouts.

Open `primitive-builder/static-load/README.md` for pose-specific joint holding torque, base reactions and passive link/elbow deflection. The comparison covers 85, 130 and 180 mm straight links. Use `primitive-builder/static_load.py` to evaluate your built structure and tool load.

## Assembly sequence

1. Review the chosen assembly STEP, exploded view and purchasing list. Start with one drive and its matched carrier and adapter. Use supplier-controlled drive dimensions and thread data to inspect register, screw engagement, bottom clearance and cable access on the delivered unit. CAD coordinates and dimensions are in mm.
2. Use `shared/individual-parts` for the rear plate, male-ended post, locating pin and passive module bodies. These single-solid STEP files preserve the native model coordinates. Use the variant's `rotary-joint` folder for its carrier and adapter. The interface and mount drawings explain datums and the nominal thread forms represented by simplified solids. Machining tolerances, material condition, surface finish and fastening procedure require first-article confirmation wherever unspecified.
3. Assemble the rear plate and four posts with the rear screws and washers. Install the carrier and stator fasteners before closing access with the rotor adapter. Fit the designated output key. Inspect the clocked interface and rotating clearance. Use the one-joint STEP and matching assembly drawing for orientation.
4. Secure and support the chain during assembly. Work from the fixed base toward the tool using the selected primitive-order CSV. Clock each incoming face about local +Z; 1 quarter turn equals 90 degrees. Seat the key at each connection and install four seam screws and washers. Keep the assembly clock distinct from the commanded motor angle. Compare each completed station to the assembly STEP.
5. For the four-axis microscope configuration, follow the foundation drawing, fit the pickup with its four M6 × 12 screws and record the counterbore and thread measurements. Use the clamp drawing for the metal pieces and the revised 25469 liner and cheek models for cable fit. Use `branch-cuts.csv` for branch stock, `clamp-clock.csv` for clamps and `wire-schedule.csv` for tray assignments. The reader is a separate microscope PCB with its own KiCad sources, footprints, drill and Gerber files.
6. For six axes, open the 313-solid STEP in `first-bench/foundation` and its two-page mounting drawing. Use the plate DXF and survey worksheet to check the actual frame. Follow the installation items in `6-axis-CHD25/installation-to-resolve.csv`. The original clock schedule is the first bench article. The alternate is an optional reconfiguration of those same parts. Compare holding, bearing and deflection limits for the intended load and workspace before choosing a route.

## Evaluate a six-axis mount or knob load

Open `electrical/output-retention/README.md` for shaft holding loads, the base tilt calculation and a manual dial torque fixture with machining files.

## Run the six-axis microscope benchmark

Open `six-axis-runtime/README.md` to run the arm, reader, camera, local model and HMS from the extracted archive. `six-axis-runtime-results` contains the portable campaign captures and independent verification results.

Use `reader-checkout/README.md` for the updated six-axis mission controller, its healthy control, and four live-model trials with faults at the reader inputs. The checkout includes the firmware source, board pad maps and a repeatable host I²C test.

Open `six-axis-recovery/README.md` for the subsequent measured-peak and midpoint experiments, held-out acquisitions and injected reader/optics faults, with preserved first-attempt outcomes.

Open `six-axis-optics/README.md` for the six-axis image-guided tests on five separate Zeiss acquisitions, both focusing sequences, the earlier interrupted trials, and the full camera and model records.

Open `six-axis-power/README.md` for the six-drive cabinet study. It includes signed shaft work at 2 ms intervals, the synchronized 48 V bus calculation, circuit simulation, speed comparison, and a reader for measured bench currents. The comparison thresholds and component values are illustrative.

## Fit and first power

The `fit-prints` folder contains 42 STLs, including the R100 CAN gauge and single-channel CAN liner, the R48 bench former for the six-axis DC harness and 39 earlier fit-check parts. Use the CHD-20 or CHD-25 adapter files matching the motor. For the HELU harness choose the liner and guide pieces from `chd-20/cabinet/roboflex-25469`. The baseline mount-ring and output-adapter prints belong to an earlier actuator. Structural and load-bearing parts call for machined materials. Source tightening torques from the validated thread, substrate, preload and retention procedure.

Commission on a restrained bench. Verify power pinout, polarity, independent branch protection, CAN addressing and termination, power-loss holding and loaded stops against the actual hardware. Measure warm and cold tool reversal and displacement under the application load. The four-axis socket was within 0.25 mm on the simulated guided route. The six-axis original free tip reached 1.064 mm calculated deflection under 10 N. Both builds require physical first-article testing.

`design-review` contains the installed four-axis render PDF, multi-sheet workbook and PCB atlas. Use each variant's CSV as the order quantity authority. The four-axis list includes interface and reference rows. The six-axis mounted BOM includes the moving structure, keyed foundation and site-selected frame hardware. The structural BOM in the purchasing folder is a subset. `SHA256SUMS.txt` covers every other file and uses paths relative to this ZIP's root.
""",
)
table(
    q6 + "/installation-to-resolve.csv",
    [
        [
            "Interface",
            "Required for powered six-axis installation",
            "Evidence to obtain",
        ],
        [
            "Bench and base",
            "Use the modeled keyed foot and 180 mm square support plate on the original clocks. Select the frame and anchors for the installation.",
            "Use the included survey worksheet, mounting reactions, actual frame stiffness and substrate data.",
        ],
        [
            "End tool",
            "The pickup and four guide stations are modeled. Design the support frame, then measure capture, rotary free play and task-specific loaded precision.",
            "Tool mass, offset, permissible side load, reversal and positioning test",
        ],
        [
            "Power",
            "Use electrical/six-axis-terminal-tray for X1. Select six branch protective devices, supply and bus-energy management for the selected duty",
            "Supplier DC input range and regeneration, measured simultaneous demand, hot operation and controlled-stop energy",
        ],
        [
            "Retention",
            "Isolation, verified independent retention and stop chain",
            "Power-off retention and actual loaded stop traces per axis",
        ],
        [
            "Data",
            "NLink or compatible validated CAN host; trunk, two end terminations and six drive-side data interfaces",
            "Supplier-controlled connectors and pinout, addressing, bus mode, completed bus test",
        ],
        [
            "Cable dress",
            "Fabricate and measure the current rounded DC routing sample. Develop moving supports, strain relief and matched mates.",
            "Survey actual connectors, OD, bend radius, workspace sweep, cable forces and repeated articulation",
        ],
        [
            "Fasteners and bearings",
            "Select preload, approved thread engagement, permissible shaft and overturning loads",
            "Supplier combined-load curve, controlled thread data, first-joint preload and slip tests",
        ],
    ],
)
with zipfile.ZipFile(r / "TriAct-primitive-builder.zip") as builder:
    assert builder.testzip() is None
    assert all(name.startswith("primitive-builder/") for name in builder.namelist())
    builder.extractall(stage)
unpack_qualified_bundle(r / "TriAct-six-axis-simulator.zip", stage)
unpack_qualified_bundle(r / "TriAct-reader-checkout.zip", stage, prefix="reader-checkout/")
power_study = stage / "six-axis-power"
shutil.copytree(p / "six-axis-power", power_study)
for name in ("README.md", "bench-capture-header.csv", "replay.py", "size.py", "circuit.py", "plot.py"):
    shutil.copyfile(m / "workcell/six_axis_power" / name, power_study / name)
for name in ("dc_link_energy.py", "dc_link_spice_model.py", "joint_mount_chd_dc_capture.py"):
    shutil.copyfile(m / name, power_study / name)
power_record = json.loads((power_study / "traces/replay.json").read_bytes())
for recorded_hash, path in (
    ("work_archive_sha256", power_study / "traces/shaft-work.npz"),
    ("runtime_manifest_sha256", stage / "six-axis-runtime/SHA256SUMS.txt"),
    ("retention_sha256", stage / "electrical/output-retention/pose-loads.npz"),
):
    if hashlib.sha256(path.read_bytes()).hexdigest() != power_record[recorded_hash]:
        raise ValueError(f"Six-axis power calculation has different inputs at {path.name}")
drive_bench = stage / "electrical/drive-power-checkout"
bench_inputs = json.loads((drive_bench / "circuit-inputs.json").read_bytes())
for mode in ("shunt", "non-sinking"):
    trace = power_study / "circuit" / (mode + ".csv.gz")
    if hashlib.sha256(trace.read_bytes()).hexdigest() != bench_inputs[mode]:
        raise ValueError(f"Drive checkout needs the matching {mode} circuit trace")
for study_name in ("six-axis-optics", "six-axis-recovery"):
    study = stage / study_name
    shutil.copytree(p / study_name, study)
    qualification = json.loads((study / "qualification.json").read_bytes())
    expected = qualification["files_sha256"]
    actual = {f.relative_to(study).as_posix() for f in study.rglob("*") if f.is_file()}
    if set(expected) != actual - {"qualification.json"}:
        raise ValueError(f"Unexpected file in {study_name}")
    for name, value in expected.items():
        if hashlib.sha256((study / name).read_bytes()).hexdigest() != value:
            raise ValueError(f"Qualification file changed at {study_name}/{name}")

optics = stage / "six-axis-optics"
recovery = json.loads((stage / "six-axis-recovery/qualification.json").read_bytes())
if recovery["focus_first_manifest_sha256"] != hashlib.sha256(
    (optics / "focus-first-sha256.txt").read_bytes()
).hexdigest():
    raise ValueError("Recovery campaign needs the matching focus-first controller")
if json.loads((optics / "inputs.json").read_bytes())["base_runtime_manifest"] != hashlib.sha256(
    (stage / "reader-checkout/six-axis-runtime/SHA256SUMS.txt").read_bytes()
).hexdigest():
    raise ValueError("Optical qualification needs the matching six-axis reader runtime")
checks = sorted(f for f in stage.rglob("*") if f.is_file())


def sha(data):
    return hashlib.sha256(data).hexdigest()


write(
    "SHA256SUMS.txt",
    "".join(
        sha(f.read_bytes()) + "  " + str(f.relative_to(stage)) + "\n" for f in checks
    ),
)
tmp = stage / "bundle.tmp"
with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    for f in [
        stage / "START-HERE.md",
        stage / "SHA256SUMS.txt",
        *(f for f in checks if f.name != "START-HERE.md"),
    ]:
        z.write(f, f.relative_to(stage))
with zipfile.ZipFile(tmp) as z:
    assert z.testzip() is None
    manifest = z.read("SHA256SUMS.txt").decode().splitlines()
    assert len(manifest) == len(z.namelist()) - 1 == len(set(z.namelist())) - 1
    for line in manifest:
        want, name = line.split("  ", 1)
        assert sha(z.read(name)) == want
    assert (
        len(
            list(
                csv.DictReader(
                    io.StringIO(z.read(q + "/purchasing/installed-bom.csv").decode())
                )
            )
        )
        == 64
    )
    six = list(
        csv.DictReader(
            io.StringIO(
                z.read(q6 + "/first-bench/purchasing/six-axis-bom.csv").decode()
            )
        )
    )
    assert sum(int(x["Quantity"]) for x in six) == 288
    for file, expected in [
        ("electrical/four-axis-terminal-tray/terminal-tray.step", 41),
        ("electrical/six-axis-terminal-tray/six-axis-terminal-tray.step", 17),
        ("electrical/harness-study/can-grip-trial/single-can-grip.step", 13),
        ("electrical/harness-study/can-grip-trial/six-grips-and-ten-exits-overlay.step", 82),
        (q + "/assembly/installed-arm.step", 375),
        (q6 + "/first-bench/assembly/six-axis.step", 294),
        (q6 + "/alternate-long-reach/six-axis.step", 294),
        (q6 + "/first-bench/foundation/six-axis-on-base.step", 313),
        (q6 + "/microscope-pickup/six-axis-with-pickup.step", 318),
        (q6 + "/microscope-pickup/six-axis-seated-focus.step", 370),
        (mission_archive + "/indexed-overhead-stations.step", 52),
        (power_dress + "/six-axis-power-dress-fit.step", 481),
        (rounded + "/installed-selection-fit.step",481),
        (can_folder + "/six-axis-dc-can.step",558),
        (mission_archive + "/six-axis-seated-focus.step", 370),
    ]:
        extracted = Path(z.extract(file, stage / "reopen"))
        assert (
            sum(len(s.Solids()) for s, _, _, _ in cq.Assembly.load(str(extracted)))
            == expected
        )
shutil.move(tmp, out)
print(out, out.stat().st_size, len(checks) + 1, sha(out.read_bytes()), flush=True)
shutil.rmtree(stage)
