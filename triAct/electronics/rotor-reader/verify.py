"""Run KiCad 9 ERC, DRC, parity and regenerate the two fabrication archives."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kicad-cli", default="kicad-cli")
    cli = parser.parse_args().kicad_cli
    report = {
        "kicad": subprocess.check_output([cli, "version"], text=True).strip(),
        "boards": [],
    }
    for directory, stem, extents, thickness in (
        (ROOT, "rotor-head", [7.70, 12.48], 0.6),
        (ROOT / "carrier", "rotor-bridge", [60, 26], 1.6),
    ):
        with tempfile.TemporaryDirectory() as scratch:
            work = Path(scratch)

            def run(*args):
                subprocess.run([cli, *map(str, args)], check=True)

            sch = directory / (stem + ".kicad_sch")
            pcb = directory / (stem + ".kicad_pcb")
            run(
                "sch",
                "erc",
                "--exit-code-violations",
                "--format",
                "json",
                "-o",
                work / "erc.json",
                sch,
            )
            run(
                "pcb",
                "drc",
                "--schematic-parity",
                "--exit-code-violations",
                "--format",
                "json",
                "-o",
                work / "drc.json",
                pcb,
            )
            layers = "F.Cu,B.Cu,F.Mask,B.Mask,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,Edge.Cuts"
            plots = work / "plots"
            run("pcb", "export", "gerbers", "--layers", layers, "-o", plots, pcb)
            run("pcb", "export", "drill", "-o", plots, pcb)
            assert (
                len(list(plots.glob("*.drl"))) >= 1
                and len(list(plots.glob("*.g??"))) >= 8
            )
            archive = directory / "fab/gerbers-drill.zip"
            archive.parent.mkdir(exist_ok=True)
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
                for f in sorted(plots.iterdir()):
                    z.write(f, f.name)
            doc = json.loads((work / "drc.json").read_text())
            erc = json.loads((work / "erc.json").read_text())
            report["boards"].append(
                dict(
                    name=stem,
                    outline_mm=extents,
                    thickness_mm=thickness,
                    erc=sum(len(s["violations"]) for s in erc["sheets"]),
                    drc=len(doc["violations"]),
                    unrouted=len(doc["unconnected_items"]),
                    parity=len(doc["schematic_parity"]),
                    sha256={
                        str(p.relative_to(ROOT)): digest(p)
                        for p in (
                            pcb,
                            sch,
                            archive,
                            directory / (stem + ".kicad_pro"),
                            directory / "connections.csv",
                            directory / "bom.csv",
                        )
                    },
                )
            )
    report["classification"] = (
        "KiCad electrical and fabrication-file study; no built or measured board"
    )
    (ROOT / "review/verification.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
