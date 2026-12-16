"""Reopen the dressed native and test new solids against the entire existing assembly and sight volumes."""

import sys
import json
import hashlib
import importlib.util
from pathlib import Path
import numpy as np
import bpy

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import assemble as A  # noqa: E402

sys.path.insert(0, str(P.parent))
import build  # noqa: E402

spec = importlib.util.spec_from_file_location("vision_audit", P.parent / "check.py")
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)
native = W.native


def run():
    iris, beam = build.mechanisms()
    cross = {}
    sight = []
    cache = {}
    loft = []
    for a, q, h in [(-40, -1, -2), (0, 0, 0), (40, 1, 2), (-40, 1, 2), (40, -1, -2)]:
        iris.height(h)
        iris.pose(a)
        beam.pose(q)
        parts, _ = native.gather()
        lo = np.array([p.low for p in parts])
        hi = np.array([p.high for p in parts])
        fitted = [p for p in parts if p.name.startswith(A.PRE)]
        loft += (
            list(np.min([p.low for p in fitted], axis=0)),
            list(np.max([p.high for p in fitted], axis=0)),
        )
        for x in fitted:
            for j in W.broad(x, lo, hi):
                y = parts[j]
                if y.name.startswith(A.PRE):
                    continue
                sig = (x.name, x.local, x.matrix.tobytes(), y.local, y.matrix.tobytes())
                if sig not in cache:
                    cache[sig] = native.solid_hit(x, y)
                if cache[sig]:
                    cross.setdefault(
                        x.name
                        + " ~ "
                        + (y.instance_root + " / " if y.instance_root else "")
                        + y.name,
                        [],
                    ).append((a, q, h))
        for st, d in build.SOURCES.items():
            for t in d["ids"]:
                o = bpy.data.objects[build.PRE + st + " | Tag " + str(t)]
                pts = np.array([o.matrix_world @ v.co for v in o.data.vertices[:4]])
                vol = W.frustum(np.asarray(d["eye"]), pts)
                for p in fitted:
                    if (
                        np.all(vol.low <= p.high)
                        and np.all(vol.high >= p.low)
                        and native.solid_hit(vol, p)
                    ):
                        sight.append([st, t, p.name, a, q, h])
        print("FIT", a, list(cross), "occluded", sight, flush=True)
    result = dict(
        native_sha256=hashlib.sha256(A.OUT.read_bytes()).hexdigest(),
        source_sha256=A.SHA,
        added_solids=len(fitted),
        bounds_mm=[
            np.min(loft[::2], axis=0).tolist(),
            np.max(loft[1::2], axis=0).tolist(),
        ],
        contacts=cross,
        occlusions=sight,
    )
    expected = set()
    for st in ("iris", "beam"):
        expected.add(f"Reader loom | {st} USB ~ DR | {st} | Cable termination boot")
        for pol in ("positive", "return"):
            expected.add(
                f"Reader loom | {st} LED {pol} terminal ~ DR | {st} | Diffused five mm illuminator"
            )
    for i in range(1, 4):
        expected.add(
            f"Reader loom | Stand loom twin saddle {i} existing loom side ~ Nosepiece index • loom branch"
        )
    for i in (1, 2):
        expected.add(
            f"Reader loom | Lamp stand-off {i} adhesive base ~ Base • lamp housing"
        )
    expected.add("Reader loom | Crossing saddle 1 ~ Base • lamp housing")
    result["unexpected_contacts"] = sorted(set(cross) - expected)
    (P / "review/fit.json").write_text(json.dumps(result, indent=2) + "\n")
    assert result["bounds_mm"][0][2] >= -0.181, result["bounds_mm"]
    assert set(cross) == expected and not sight, (set(cross) ^ expected, sight)


if __name__ == "__main__":
    run()
