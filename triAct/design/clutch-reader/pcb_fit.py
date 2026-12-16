"""Cross-check the active board addition against the nine-cartridge donor and installation tolerances."""

from pathlib import Path
import json
import sys
import hashlib
import numpy as np

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
from fit import Part, boxgap, gap
from electrical import slab, SOURCE


def run(directory):
    data = np.load(directory / "core.npz")
    parts = [
        Part(str(n), data["v" + str(i)], data["f" + str(i)])
        for i, n in enumerate(data["names"])
    ]
    g = json.loads(SOURCE.read_text())
    errs = {}
    lower = {}
    actual_mat = {}
    for a in parts:
        if not (
            a.n.startswith(("CR | Rev D ", "CR | Pad ", "CR | head U", "CR | main R"))
        ):
            continue
        if a.n.startswith("CR | Rev D "):
            kind = "part"
            ref = a.n.split()[-1]
            side = "main"
        elif a.n.startswith("CR | Pad "):
            kind = "terminal"
            ref = a.n.split()[3]
            side = a.n.split()[-1]
        else:
            kind = "land"
            side = a.n.split()[2]
            ref = a.n.split()[3]
        board = (
            "Integrated PCB | 0.80 mm FR4"
            if side == "main"
            else "CR | Rigid sensor card"
        )
        allowed = {board}
        if kind == "part":
            allowed |= {
                b.n for b in parts if b.n.startswith("CR | main " + ref + " pad ")
            }
        elif kind == "land":
            allowed.add(
                "CR | Rev D " + ref
                if side == "main"
                else f"CR | {'ENG' if ref == 'U1' else 'REL'} GP1S396HCPSF"
            )
        elif kind == "terminal":
            allowed |= {
                b.n
                for b in parts
                if b.n.startswith(f"CR | Wire {ref} ") and b.n.endswith(side + " tin")
            }
        # The four actual 0603s must fit their allocated protrusion even when supplied at the full reserved height.
        probe = a
        if kind == "part":
            r = next(x for x in g["main"]["added_bodies"] if x["ref"] == ref)
            lo = a.lo.copy()
            lo[2] = 39.84 - r["clearance_reserve_height_mm"]
            probe = Part("maximum drawing envelope " + ref, *slab(lo, a.hi))
        best = (100.0, None)
        mated = []
        for b in sorted(
            (b for b in parts if b is not a), key=lambda b: boxgap(probe, b)
        ):
            if boxgap(probe, b) > best[0] + 1e-5:
                break
            d = max(0.0, gap(probe, b))
            if b.n in allowed:
                if d < 0.00003:
                    mated.append(b.n)
                continue
            if d < 0.00003:
                errs.setdefault(a.n, []).append(b.n)
            if d < best[0]:
                best = (d, b.n)
        lower[a.n] = best
        actual_mat[a.n] = mated
    archive = P.parents[1] / "electronics/clutch-reader"

    def hashed(f):
        return hashlib.sha256(f.read_bytes()).hexdigest()

    out = {
        "native_sha256": json.loads((P / "review/installed.json").read_text())[
            "native_sha256"
        ],
        "electrical_geometry_sha256": hashed(SOURCE),
        "pcbs_sha256": {
            k: hashed(archive / p)
            for k, p in (
                ("main", "main/pod-clutch.kicad_pcb"),
                ("head", "head/clutch-head.kicad_pcb"),
            )
        },
        "surveyed_pad_or_passive_count": len(lower),
        "nearest_non_mating_mm": lower,
        "mating_surfaces": actual_mat,
        "unexpected": errs,
    }
    (P / "review/pcb-fit.json").write_text(json.dumps(out, indent=2) + "\n")
    print(errs, flush=True)
    assert not errs and len(lower) == 30


if __name__ == "__main__":
    run(Path(sys.argv[1]))
