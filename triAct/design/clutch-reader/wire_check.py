"""Reopen-mesh routing interference and continuous analytic minimum bend radius of stationary leads."""

from pathlib import Path
import json
import sys
import numpy as np
from numpy.polynomial import Polynomial as Poly

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import harness
from fit import Part, boxgap, gap


def radius(i):
    # If D=dot(B',B'), C=dot(B'×B'',B'×B''), then R²=D³/C. Inspect all real
    # derivatives' roots of 3 D' C - D C' on the cubic's closed unit interval.
    t = np.array([0.0, 1 / 3, 2 / 3, 1.0])
    p = harness.bezier(i, t)[0]
    xyz = [Poly.fit(t, p[:, j], 3).convert() for j in range(3)]
    v = [k.deriv() for k in xyz]
    a = [k.deriv() for k in v]
    cross = [
        v[(j + 1) % 3] * a[(j + 2) % 3] - v[(j + 2) % 3] * a[(j + 1) % 3]
        for j in range(3)
    ]
    D = sum(k * k for k in v)
    C = sum(k * k for k in cross)
    critical = (3 * D.deriv() * C - D * C.deriv()).roots()
    points = [0.0, 1.0] + [
        float(r.real) for r in critical if abs(r.imag) < 1e-7 and 0 <= r.real <= 1
    ]
    r = min(np.sqrt(D(x) ** 3 / C(x)) for x in points)
    assert r > 3.05
    return float(r)


def run(scratch):
    d = np.load(scratch / "core.npz")
    parts = [
        Part(str(n), d["v" + str(i)], d["f" + str(i)]) for i, n in enumerate(d["names"])
    ]
    contacts = {}
    unexpected = {}
    rows = []
    all_wire = [p for p in parts if p.n.startswith("CR | Wire ")]
    for i, net in enumerate(harness.NETS):
        own = [p for p in all_wire if p.n.startswith(f"CR | Wire {i + 1} ")]
        assert len(own) == 5
        for a in own:
            got = []
            near = (999, "")
            for b in sorted(
                (p for p in parts if p is not a), key=lambda p: boxgap(a, p)
            ):
                coarse = boxgap(a, b)
                if coarse > max(0.03, near[0]):
                    break
                dist = max(0.0, gap(a, b))
                same = b in own
                # Mechanical solids carry bare-end termination fillets at the specific two lands.
                joint = (
                    (a.n.endswith("head tin") and b.n == "CR | Rigid sensor card")
                    or (
                        a.n.endswith("main tin")
                        and b.n == "Integrated PCB | 0.80 mm FR4"
                    )
                    or (a.n.endswith(" tin") and b.n.startswith(f"CR | Pad {i + 1} "))
                )
                if dist < 0.00003:
                    got.append(b.n)
                    if not (same or joint):
                        unexpected.setdefault(a.n, []).append(b.n)
                if not (same or joint) and dist < near[0]:
                    near = (dist, b.n)
            contacts[a.n] = got
            if a.n.endswith("ETFE"):
                pts = harness.path(i)
                length = float(np.linalg.norm(np.diff(pts, axis=0), axis=1).sum())
                rows.append(
                    {
                        "number": i + 1,
                        "net": net,
                        "nominal_cut_length_to_model_tips_mm": length,
                        "minimum_continuous_bend_radius_mm": radius(i),
                        "mesh_gap_mm": near[0],
                        "nearest_nonmating_solid": near[1],
                    }
                )

        def touched(key, other):
            return any(
                s.endswith(other)
                for s in contacts[next(o.n for o in own if o.n.endswith(key))]
            )

        assert all(
            touched(*pair)
            for pair in (
                ("head tin", "head strand"),
                ("head strand", "ETFE"),
                ("main strand", "ETFE"),
                ("main tin", "main strand"),
            )
        )
    out = {
        "native_sha256": json.loads((P / "review/installed.json").read_text())[
            "native_sha256"
        ],
        "outside_diameter_bound_mm": 0.65,
        "assumed_bend_screen_mm": 3.05,
        "net_routes": rows,
        "unexpected_contacts": unexpected,
        "contacts": contacts,
    }
    (P / "review/wire-fit.json").write_text(json.dumps(out, indent=2) + "\n")
    print(rows, unexpected, flush=True)
    assert not unexpected, unexpected


if __name__ == "__main__":
    run(Path(sys.argv[1]))
