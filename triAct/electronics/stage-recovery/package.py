"""Verify manufacturing donors; write the deterministic board/programming kit on request."""

import argparse
import csv
import hashlib
import importlib.util
import io
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TRI = ROOT / "triAct"
E = TRI / "electronics"
F = TRI / "firmware"
H = E / "rotor-reader"
S = F / "stm32/review"
C = F / "hub/review"
BASE = E / "dry-build/clutch-review"
MECH = TRI / "design/rotor-reader"
REVIEW = HERE / "review"
OUT = REVIEW / "Gemko-XY-build.zip"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load(p):
    return json.loads(p.read_bytes())


def collect():
    bundle, paths = {}, {}

    def gather(name, p):
        data = p.read_bytes()
        if name in bundle:
            raise ValueError(f"Duplicate archive path {name}")
        bundle[name] = data
        paths[str(p.relative_to(ROOT))] = sha(data)

    for name in (
        "README.md",
        "programming.csv",
        "pair-bom.csv",
        "preflight.py",
        "image_check.py",
        "fixture_clock.py",
        "rebuild.sh",
        "package.py",
    ):
        gather(name, HERE / name)
    for name in ("arm-matrix.json", "pair.json", "fixture-clock.json"):
        gather("tests/" + name, REVIEW / name)
    for name in ("native-checkout.json", "TriAct-Pico-hub.json"):
        gather("tests/hub/" + name, C / "rotor-recovery" / name)
    gather("tests/pod/target.json", S / "rotor-recovery/TriAct-G031K8-clutch.json")
    gather("tests/pod/seven-original.json", S / "TriAct-G031K8-clutch.json")
    gather("tests/rotor-reader.json", TRI / "rotor_reader/review/native-checkout.json")
    gather("tests/pcb.json", H / "review/verification.json")
    gather("base/nine-guarded-dry-electrical.zip", BASE / "clutch-electrical.zip")
    m = load(BASE / "manifest.json")
    if (
        (m["installed_pcbs"], m["board_types"]) != (38, 11)
        or not m["native_erc_drc_all"]
        or not m["electrical_terminal_parity_all"]
    ):
        raise ValueError("Incompatible base electrical release")
    with ZipFile(BASE / "clutch-electrical.zip") as z:
        if (
            z.read("pod-clutch/TriAct-G031K8-clutch.bin")
            != (S / "TriAct-G031K8-clutch.bin").read_bytes()
        ):
            raise ValueError(
                "The parent packet does not contain the retained seven-axis image"
            )
        for b in m["boards"]:
            if sha(z.read(b["board"] + "/fabrication.zip")) != b["fabrication_sha256"]:
                raise ValueError("Base manufacturing archive mismatch " + b["board"])
    for b in load(H / "review/verification.json")["boards"]:
        if any(b[k] for k in ("erc", "drc", "unrouted", "parity")):
            raise ValueError("Unverified sensor board")
        for fn, expected in b["sha256"].items():
            p = H / fn
            if sha(p.read_bytes()) != expected:
                raise ValueError("Board source changed " + fn)
            gather("boards/" + b["name"] + "/" + p.name, p)
    for p in sorted(H.rglob("*")):
        if p.is_file() and (
            p.suffix in (".kicad_sym", ".kicad_mod")
            or p.name in ("fp-lib-table", "sym-lib-table")
        ):
            libroot = H / "carrier" if p.is_relative_to(H / "carrier") else H
            gather(
                "boards/"
                + ("rotor-bridge/" if libroot != H else "rotor-head/")
                + str(p.relative_to(libroot)),
                p,
            )
    for rel in ("RR01", "RR02", "RR03", "RR04", "RR05", "RR06", "RR07", "RR08"):
        gather("motor-fit/" + rel + ".step", MECH / "cad" / (rel + ".step"))
    for name in ("Rotor-reader-interface.pdf", "parts.json", "RR07.stl", "RR08.stl"):
        gather("motor-fit/" + name, MECH / "cad" / name)
    slices = load(MECH / "review/guide-slices.json")
    for guide in ("RR07", "RR08"):
        if sha(bundle["motor-fit/" + guide + ".stl"]) != slices[guide]["stl_sha256"]:
            raise ValueError("Cable guide differs from sliced part: " + guide)
    rack_fit = load(MECH / "review/bridge-fit.json")
    if rack_fit["rack_vs_other_apparatus"] or rack_fit["crossed_wire_pairs"]:
        raise ValueError("Unexpected rack or cable contact")
    for axis in ("AX03", "AX04"):
        if rack_fit["assignments"][axis]["separate_terminal_conductor_count"] != 6:
            raise ValueError("Incomplete GH6 termination: " + axis)
    for name in ("bridge-fit.json", "guide-slices.json"):
        gather("motor-fit/" + name, MECH / "review" / name)
    model_dir = MECH / "pair/review"
    model_fit = load(model_dir / "geometry.json")
    branches = model_fit["sensor_branches"]
    if (
        not model_fit["passed"]
        or model_fit["complete_donor_sha256"] != rack_fit["native_sha256"]
        or set(branches["circuits"]) != {"AX03", "AX04"}
        or branches["guarded_clutch_forks"] != 9
        or branches["unpopulated_card_lanes"] != 7
    ):
        raise ValueError("Stage-pair geometry or donor mismatch")
    native_path = model_dir / "Stage-pair-workstation.blend"
    with native_path.open("rb") as src:
        model_digest = hashlib.file_digest(src, "sha256").hexdigest()
    if model_digest != model_fit["native_sha256"]:
        raise ValueError("Stage-pair native differs from reopened check")
    paths[str(native_path.relative_to(ROOT))] = model_digest
    gather("motor-fit/stage-pair-geometry.json", model_dir / "geometry.json")
    for name in ("Stage datum fittings.step", "Stage datum marks.svg"):
        gather("stage-camera/" + name, TRI / "design/stage-datum/cad" / name)
    fixed_target = TRI / "design/stage-datum/foot21"
    gather("stage-camera/Fixed 21 rear target.step", fixed_target / "Fixed 21 rear target.step")
    gather("stage-camera/fixed-21-assembly.md", fixed_target / "README.md")
    gather("stage-camera/fixed-21-fit.json", fixed_target / "geometry.json")
    gather("stage-camera/design.md", TRI / "design/stage-datum/README.md")
    gather("stage-camera/commission.md", TRI / "stage_datum/README.md")
    gather("rotor/commission.md", TRI / "rotor_reader/README.md")
    gather("boards/assembly.md", H / "README.md")
    for name, folder, base, sourcebase in [
        ("pod-stage", S / "rotor-recovery", "TriAct-G031K8-clutch", F / "stm32"),
        ("pod-seven", S, "TriAct-G031K8-clutch", None),
        ("hub", C / "rotor-recovery", "TriAct-Pico-hub", ROOT),
    ]:
        doc = load(folder / (base + ".json"))
        for ext in (("bin", "elf", "uf2") if name == "hub" else ("bin", "elf")):
            p = folder / (base + "." + ext)
            if sha(p.read_bytes()) != doc[ext + "_sha256"]:
                raise ValueError("Image mismatch " + p.name)
            gather("program/" + name + "/" + p.name, p)
        if sourcebase is not None:
            for n, d in doc["source_sha256"].items():
                p = (sourcebase / n).resolve()
                if sha(p.read_bytes()) != d:
                    raise ValueError("Target source revision changed " + n)
                paths[str(p.relative_to(ROOT))] = d
    b = TRI / "rotor_reader/bridge/review/rotor-bridge-rp2040.bin"
    gather("program/rotor/" + b.name, b)
    for name, digest in load(TRI / "rotor_reader/review/native-checkout.json")[
        "sha256"
    ].items():
        if name.startswith("bridge/build/"):
            continue
        p = TRI / "rotor_reader" / name
        if sha(p.read_bytes()) != digest:
            raise ValueError("Observed bridge/host source mismatch " + name)
        paths[str(p.relative_to(ROOT))] = digest
    spec = importlib.util.spec_from_file_location(
        "uf2", ROOT / "hardware/actuator/firmware/tools/bin2uf2.py"
    )
    uf2 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(uf2)
    data = b.read_bytes()
    encoded = uf2.encode(data)
    if uf2.decode(encoded) != data + bytes([255]) * (-len(data) % 256):
        raise ValueError("Bridge UF2 mismatch")
    bundle["program/rotor/rotor-bridge-rp2040.uf2"] = encoded
    # The source-dated, unmodified binary has exactly one full CDC configuration
    # header with total length 75, two interfaces, bus-powered, bMaxPower 125 x 2mA.
    desc = bytes.fromhex("09 02 4b 00 02 01 00 80 7d")
    if data.count(desc) != 1:
        raise ValueError("USB reader power descriptor changed")
    rows = list(csv.DictReader((HERE / "programming.csv").open()))
    for row in rows:
        if "program/" + row["flash_image"] not in bundle:
            raise ValueError("Missing role image")
    if [r["station"] for r in rows] != ["AX%02d" % n for n in range(1, 10)] + [
        "HUB",
        "RR-X",
        "RR-Y",
    ]:
        raise ValueError("Incomplete programming plan")
    for row in rows[:9]:
        if row["flash_image"].startswith("pod-stage/") != (
            row["station"] in ("AX03", "AX04")
        ):
            raise ValueError("Incorrect guarded stage port")
    for field in ("reader_uid", "head_uid", "pod_uid", "calibration_digest"):
        if len({r[field] for r in load(REVIEW / "pair.json")["readers"].values()}) != 2:
            raise ValueError("Reader fixture did not exercise two independent stations")
    if not load(REVIEW / "pair.json")["duplicate_source_refused"]:
        raise ValueError("Duplicate reader check absent")

    def digest_lines(entries):
        return "".join(f"{v}  {k}\n" for k, v in sorted(entries.items())).encode()

    bundle["FILES.sha256"] = digest_lines({k: sha(v) for k, v in bundle.items()})
    stream = io.BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for name, contents in sorted(bundle.items()):
            info = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.external_attr = (0o755 if name.endswith(".sh") else 0o644) << 16
            archive.writestr(info, contents, compresslevel=9)
    files = stream.getvalue()
    paths[str(OUT.relative_to(ROOT))] = sha(files)
    return files, digest_lines(paths)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--release",
        action="store_true",
        help="intentionally regenerate packet and seal",
    )
    a = p.parse_args()
    files, seals = collect()
    seal = REVIEW / "release.sha256"
    if a.release:
        OUT.write_bytes(files)
        seal.write_bytes(seals)
    elif (OUT.read_bytes(), seal.read_bytes()) != (files, seals):
        raise SystemExit("Kit differs from sealed files")
    print(
        f"{len(files):,} bytes; SHA-256 {sha(files)}; 42 installed PCBs / 13 types; 2 rotor heads + 2 permanent bridges"
    )
