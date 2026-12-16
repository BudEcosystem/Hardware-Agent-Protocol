"""Collect the three fitted-interface first-article files for a workshop quotation."""

import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent


def main():
    contents = {}

    def put(name, data):
        assert name not in contents, name
        contents[name] = data

    def include(path, destination=None):
        put(destination or path.relative_to(HERE).as_posix(), path.read_bytes())

    include(HERE / "iris/cad/AX07-linkage.step", "AX07-Iris/assembly.step")
    with ZipFile(HERE / "iris/cad/parts.zip") as source:
        for n in source.namelist():
            if n.endswith((".step", ".json")):
                put("AX07-Iris/parts/" + n, source.read(n))
    for p in sorted((HERE / "iris/review/print").glob("*.stl")):
        include(p, "AX07-Iris/print-fit/" + p.name)
    include(HERE / "iris/review/slices.json", "AX07-Iris/print-fit/slicer-check.json")
    for p in sorted((HERE / "beam/cad").iterdir()):
        if p.suffix in (".step", ".stl", ".pdf", ".json"):
            folder = "print-fit/" if p.suffix == ".stl" else ""
            include(p, "AX08-Beam/" + folder + p.name)
    include(
        HERE / "beam/review/Fit-prints.json", "AX08-Beam/print-fit/slicer-check.json"
    )
    for p in sorted((HERE / "condenser/cad").glob("*.step")):
        include(p, "AX09-Condenser/" + p.name)
    for comp, axis in (
        ("iris", "AX07-Iris"),
        ("beam", "AX08-Beam"),
        ("condenser", "AX09-Condenser"),
    ):
        # Preserve the author's working dimensions, materials, tolerances and operation notes.
        guide = (HERE / comp / "README.md").read_text()
        put(axis + "/Design-notes.md", guide.encode())
    include(HERE / "review/Fitted-controls.webp", "Installed-controls.webp")
    include(HERE / "review/Workstation.webp", "Installed-workstation.webp")
    include(
        HERE.parents[1] / "electronics/TriAct-build-cost-INR.xlsx",
        "TriAct-build-cost-INR.xlsx",
    )
    text = """GEMKO • FITTED INTERFACES FOR SHOP REVIEW

Quote one set of each of the three add-on mechanisms in millimetres for a single first article. The nine motor cartridges, existing microscope and remaining workstation are priced separately in the included workbook.

AX07-Iris — Start with assembly.step. Individual custom solids and the part descriptions are in parts/. The six oriented STLs in print-fit/ are prototype prints. Quote the selected core, housing, journals, pins, clamps and finished mechanisms against the actual mating parts.

AX08-Beam — Use AX08 linkage.step for the assembly and AX08-fixture-dimensions.pdf for working dimensions. The separate formed conduit and its centreline specify the route. The seven print-fit/ STLs are fit gauges. Quote bought-in items in parts.json separately where minimum packs affect the purchase.

AX09-Condenser — Four machined pieces plus drilling two holes in the retrofit jacket. The fork and nutplate use the pod frame. The bridge and keeper use the stand frame. Quote M2×8 and M3×16 fasteners and fit to the existing M4 shoe and focus yoke. The jacket and microscope casting are different parts.

Each directory carries design notes. Links in those notes refer to the full project. The installed pictures identify the assembly. Source-checksums.json authenticates every supplied file against the package.

The proposed fits need real control dimensions, loaded force checks and inspection of the purchased components before production. Request separate prices for setup, recurring machining, stock and hardware, inspection, fitting, taxes and freight. For a combined order, credit any setup or parts already included elsewhere in the build. Workbook rows 159–161 accept the net additional prices.
"""
    put("Read-me-first.txt", text.encode())
    sums = {n: hashlib.sha256(b).hexdigest() for n, b in sorted(contents.items())}
    put(
        "Source-checksums.json",
        (json.dumps(sums, indent=2, ensure_ascii=False) + "\n").encode(),
    )
    path = HERE / "review/Shop-review.zip"
    tmp = io.BytesIO()
    with ZipFile(tmp, "w", compression=ZIP_DEFLATED, compresslevel=6) as z:
        for n, b in sorted(contents.items()):
            z.writestr(n, b)
    with ZipFile(tmp) as z:
        assert not z.testzip() and all(
            hashlib.sha256(z.read(n)).hexdigest() == v for n, v in sums.items()
        )
        assert len([n for n in z.namelist() if n.endswith(".stl")]) == 13
        assert (
            len(
                [
                    n
                    for n in z.namelist()
                    if n.startswith("AX09-Condenser/") and n.endswith(".step")
                ]
            )
            == 4
        )
    path.write_bytes(tmp.getvalue())


if __name__ == "__main__":
    main()
