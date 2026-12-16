"""Check full CAN spans on recorded live-agent and legacy microscope motion samples."""

import argparse
import json
from hashlib import sha256
from tempfile import TemporaryDirectory
import numpy as np
from joint_mount_chd25_can_spans import WORK, DATA, LAYOUT, campaign, path, separated
from joint_mount_chd25_fillet_fit import world_path, native, matrix
from joint_mount_chd25_fillet_review import sample_errors
from joint_mount_chd25_fillet_route import body_gap, extra_hardware_gap
from joint_mount_chd25_can_replay import BOXES
from kit import transform


def box_gap(pts, lo, hi, cover, rad, cap=120.0):
    lo, hi = np.array(lo), np.array(hi)
    lower = (
        np.linalg.norm(
            np.maximum(0, np.maximum(pts.min(1) - hi, lo - pts.max(1))), axis=1
        )
        - cover
        - rad
    )
    ix = np.flatnonzero(lower < cap)
    if len(ix):
        lower[ix] = (
            np.linalg.norm(
                np.maximum(0, np.maximum(pts[ix] - hi, lo - pts[ix])), axis=2
            ).min(1)
            - cover[ix]
            - rad
        )
    return lower


def batch_clearance(mounts, can, dc, q, fn, fixture):
    group = np.array([0] * 15 + list(range(1, 6)), dtype=np.int32)
    names = [f"P{r[1]} J{r[0]}-J{r[0] + 1}" for r in dc] + [
        f"CAN J{i}-J{i + 1}" for i in range(1, 6)
    ]
    ra, rb = np.triu_indices(20, 1)
    a, b = ra[group[ra] != group[rb]], rb[group[ra] != group[rb]]
    n = 36
    f = np.array([LAYOUT.frames(x)[0][::2] for x in q])
    world = []
    errors = []
    env = []
    envname = []
    for r in dc:
        pts, _, v = world_path(r, q, f, 28)
        world.append(pts)
        errors.append(sample_errors(r, q, v, 28))
    for j, r in enumerate(can):
        pts, err, total, straight, _, cover = path(j, mounts, q[:, j], r, n)
        if not (
            np.all(np.isfinite(pts))
            and np.all(straight > 0)
            and np.all(abs(total - r[0]) < 0.001)
        ):
            raise ValueError(
                f"CAN span J{j + 1}-J{j + 2} cannot maintain its length and bend radius at this pose"
            )
        pts = pts @ f[:, j, :3, :3].transpose(0, 2, 1) + f[:, j, None, :3, 3]
        world.append(pts)
        errors.append(err)
        checks = {
            "joint cylinders": body_gap(pts, f, cover) - 2.0,
            "posts, ribs and DC clamps": extra_hardware_gap(
                pts, f, cover, (100, 10, 0, 0, 0), [0, 3, 1, 1, 1, 3], n
            )
            - 2.0,
        }
        for k, m in enumerate(mounts["placements"]):
            p = (pts - f[:, k, None, :3, 3]) @ f[:, k, :3, :3]
            T = transform(z=m["shift_z_mm"], roll_z=m["clock_deg"])
            p = (p - T[:3, 3]) @ T[:3, :3]
            # Own straight lead is axial in its grip from the face onward.
            if j == k:
                p = p[:, n:]
            if j + 1 == k:
                p = p[:, :-n]
            checks[f"J{k + 1} CAN grip"] = np.minimum.reduce(
                [box_gap(p, lo, hi, cover, 4.75) for lo, hi in BOXES]
            )
        checks["fixture envelopes"] = np.minimum.reduce(
            [box_gap(pts, lo, hi, cover, 4.75) for lo, hi in fixture.values()]
        )
        vals = np.array(list(checks.values()))
        env.append(vals.min(0))
        envname.append(
            [f"{names[j + 15]} to {list(checks)[i]}" for i in vals.argmin(0)]
        )
    env = np.array(env)
    eidx = env.argmin(0)
    env_label = [envname[i][k] for k, i in enumerate(eidx)]
    world = np.array(world)
    errors = np.array(errors)
    lo = []
    hi = []
    witness = []
    for k in range(len(q)):
        chord = matrix(fn, world[:, k], group, 100.0)[a, b] - np.where(a < 15, 7.5, 9.5)
        e = errors[a, k] + errors[b, k]
        lower = chord - e
        upper = chord + e
        i = lower.argmin()
        lo.append(lower[i])
        hi.append(upper.min())
        witness.append([names[a[i]], names[b[i]]])
    return env.min(0), env_label, np.asarray(lo), witness, np.asarray(hi)


def verify(sparse=False):
    mounts = json.loads((WORK / "grip-replay.json").read_bytes())
    schedule = WORK / "full-span-design.json"
    doc = json.loads(schedule.read_bytes())
    assert (
        doc["grip_sha256"]
        == sha256((WORK / "grip-replay.json").read_bytes()).hexdigest()
    )
    can = doc["rows"]
    dc = json.loads((DATA / "installed-selection.json").read_bytes())["rows"]
    installed, sources = campaign()
    legacy = json.loads((DATA / "installed-selection-replay.json").read_bytes())["rows"]
    angles = np.vstack([installed, [r["pose_deg"] for r in legacy]])
    qs, inverse = np.unique(angles, axis=0, return_inverse=True)
    weights = [
        np.bincount(idx, minlength=len(qs))
        for idx in (inverse[: len(installed)], inverse[len(installed) :])
    ]
    if sparse:
        ix = separated(qs, 80)
        qs = qs[ix]
        weights = [np.ones(len(qs), int)]
    sets = (
        ["screen"]
        if sparse
        else ["installed live-agent campaign", "earlier motion regression"]
    )
    stats = {s: {} for s in sets}

    def record(label, values, witness, start, upper=None):
        for case, w in zip(sets, weights):
            weight = w[start : start + len(values)]
            active = np.flatnonzero(weight)
            if not len(active):
                continue
            d = stats[case].setdefault(
                label,
                dict(samples=0, positive_lower=0, confirmed_hit=0, min_lower_mm=1e5),
            )
            d["samples"] += int(weight.sum())
            d["positive_lower"] += int(weight[values > 0].sum())
            if upper is not None:
                d["confirmed_hit"] += int(weight[upper < 0].sum())
            k = active[np.argmin(values[active])]
            if values[k] < d["min_lower_mm"]:
                d.update(
                    min_lower_mm=float(values[k]),
                    pose_deg=qs[start + k].tolist(),
                    limiting=witness[k],
                )

    fixture = json.loads((DATA.parent / "fixture-bounds.json").read_bytes())
    length_check = []
    for j, r in enumerate(can):
        deg = np.linspace(-65, 65, 521)
        _, _, L, st, _, _ = path(j, mounts, deg, r, 2)
        length_check.append(
            dict(
                span=j + 1,
                length_mm=r[0],
                max_residual_mm=float(abs(L - r[0]).max()),
                min_tangent_mm=float(st.min()),
            )
        )
    assert all(
        r["min_tangent_mm"] > 0 and r["max_residual_mm"] < 1e-4 for r in length_check
    )
    with TemporaryDirectory() as tmp:
        fn = native(tmp)
        for start in range(0, len(qs), 32):
            q = qs[start : start + 32]
            eg, ew, lo, ww, hi = batch_clearance(mounts, can, dc, q, fn, fixture)
            record("hardware envelope", eg, ew, start)
            record("cable pairs", lo, ww, start, hi)
    report = dict(
        schedule_sha256=sha256(schedule.read_bytes()).hexdigest(),
        missions=sources,
        samples=stats,
        full_range_deg=[-65, 65],
        length_check=length_check,
        unique_poses_tested=len(qs),
    )
    (WORK / ("span-screen.json" if sparse else "span-replay.json")).write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(json.dumps(stats), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sparse", action="store_true")
    verify(p.parse_args().sparse)
