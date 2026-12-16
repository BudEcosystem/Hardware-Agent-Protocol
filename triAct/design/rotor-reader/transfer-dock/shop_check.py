"""Reopen shop STEP files and verify their exact volumes against generated solids."""

from pathlib import Path
import hashlib, json
import cadquery as cq
from solids import parts, T, P
from contact_parts import shoe, heel


def main():
    objects = parts()
    additional = (
        "FD08 insulated probe socket",
        "FD08 insulated sleeve retainer",
        "FD09 nonmarking",
        "FD09 lower fitted",
        "FD11 isolated resistive",
        "FD14 return witness contact",
        "FD02 underside clamp shoe",
    )
    extras = T / "additional"
    extras.mkdir(exist_ok=True)
    for n, (_, _, shape) in objects.items():
        if n.startswith(additional):
            cq.exporters.export(shape, str(extras / (n.replace(" ", "-") + ".step")))
    records = json.loads((T / "docks.json").read_text())
    jaws = json.loads((T / "contact-index.json").read_text())
    geom = {
        **{"near / " + k: v for k, v in shoe(-1, 0).items()},
        **{"far / " + k: v for k, v in shoe(1, 0).items()},
        **{"heel / " + k: v for k, v in heel(0).items()},
    }
    receipt = {}
    for f in sorted(T.rglob("*.step")):
        s = cq.importers.importStep(str(f)).val()
        key = f.name.split("-")[0]
        if f.parent == extras:
            n = next(n for n in objects if n.replace(" ", "-") == f.stem)
            expected = objects[n][2].Volume()
        elif key.startswith("S"):
            expected = geom[jaws[key]].Volume()
        else:
            expected = objects[records[key]["name"]][2].Volume()
        ok = (
            s.isValid()
            and len(s.Solids()) == 1
            and abs(s.Volume() - expected) < max(1e-4, 0.00002 * expected)
        )
        assert ok, (f, s.Volume(), expected)
        receipt[str(f.relative_to(P))] = dict(
            sha256=hashlib.sha256(f.read_bytes()).hexdigest(), volume_mm3=s.Volume(), solid_count=1
        )
    out = P / "review/step-check.json"
    out.write_text(json.dumps({"checked": receipt}, indent=2) + "\n")


if __name__ == "__main__":
    main()
