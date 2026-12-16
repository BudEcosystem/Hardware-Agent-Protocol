"""Independently fit shutter displacement and replay shifted or nominal camera coordinates."""

import argparse
from itertools import product

import numpy as np
from scipy.ndimage import map_coordinates
from PIL import Image

from bead_volume import BeadCamera, SCALE
from joint_mount_chd_fractional_trial import (
    ROOT,
    OUT,
    FILE,
    CASES,
    installation,
    read,
    digest,
    write_json,
)
from joint_mount_chd_parked_audit import image, verify as parked_check
from joint_mount_chd_reference_verify import verify as motion_check
from joint_mount_chd_reference_audit import transport
from rack_bead_focus import MIN_PEAK_DN, MAX_PEAK_DN


def fit(frame, template):
    # Enumerate the entire fine grid. Shift the template with separable sample
    # weights, then compare the winner directly with the alternate pixel interpolator.
    y, x = np.indices((40, 40))
    refxy = np.array([y + 4.5, x + 4.5])
    fixed = map_coordinates(frame, refxy, order=1, prefilter=False)
    best = None
    possible = np.arange(-128, 129) / 128
    for iy, ix in product((-1, 0, 1), repeat=2):
        shifts = [possible[np.floor(possible + 0.5) == k] for k in (iy, ix)]
        dy, dx = map(np.ravel, np.meshgrid(*shifts, indexing="ij"))
        u, v = dx + 0.5 - ix, dy + 0.5 - iy
        W = np.column_stack(((1 - u) * (1 - v), u * (1 - v), (1 - u) * v, u * v))
        T = np.stack(
            [
                template[4 + iy + a : 44 + iy + a, 4 + ix + b : 44 + ix + b].ravel()
                for a, b in ((0, 0), (0, 1), (1, 0), (1, 1))
            ]
        )
        mean = T.mean(axis=1)
        T = T - mean[:, None]
        mu = W @ mean
        cross = W @ (T @ (fixed - fixed.mean()).ravel()) / fixed.size
        var = np.einsum("ij,ij->i", W @ (T @ T.T / fixed.size), W)
        g = np.clip(cross / np.maximum(var, 1e-12), 0.9, 1.1)
        dark = np.clip(fixed.mean() - g * mu, -2, 2)
        sq = (
            fixed.var()
            + g * g * var
            - 2 * g * cross
            + (fixed.mean() - g * mu - dark) ** 2
        )
        k = int(np.argmin(sq))
        item = (sq[k], dx[k], dy[k], g[k], dark[k])
        if best is None or item < best:
            best = item
    _, dx, dy, g, dark = best
    predicted = map_coordinates(
        template, refxy + np.array([dy, dx])[:, None, None], order=1, prefilter=False
    )
    res = fixed - predicted * g - dark

    def bins(a):
        return a.reshape(10, 4, 10, 4).mean(axis=(1, 3)).ravel()

    f, t = map(bins, (fixed, predicted))
    corr = np.corrcoef(f, t)[0, 1] if min(np.ptp(f), np.ptp(t)) >= 8 else 0
    return dict(
        rms=float(np.linalg.norm(res) / 40),
        xy=[dx, dy],
        correlation=corr,
        quadrant=max(
            np.linalg.norm(v) / 20 for h in np.vsplit(res, 2) for v in np.hsplit(h, 2)
        ),
    )


def verify_phase(folder, task, spec, gate):
    refs = {}
    for label, rec in spec["gallery"].items():
        shots = [image(ROOT / rec["run"], fid, h) for fid, h in rec["files"].items()]
        y, x = np.indices((40, 40))
        noise = np.median(
            [
                np.linalg.norm(
                    map_coordinates(
                        shots[a] - shots[b],
                        [y + 4.5, x + 4.5],
                        order=1,
                        prefilter=False,
                    )
                )
                / 40
                for a, b in ((0, 1), (0, 2), (1, 2))
            ]
        )
        refs[label] = np.median(shots, axis=0), noise
    live = read(folder / "result.json")
    frames = next(c["result"] for c in live["calls"] if c["name"] == "stream_frames")
    shifts = []
    hits = []
    for f, receipt in zip(frames, gate["phase_shutters"], strict=True):
        img = image(folder, f["frame_id"], f["sha256"])
        fits = {k: fit(img, v[0]) for k, v in refs.items()}
        first, second = sorted(fits, key=lambda k: fits[k]["rms"])[:2]
        winner = fits[first]
        noise = refs[first][1]
        gap = fits[second]["rms"] - winner["rms"]
        assert first == receipt["best"] and second == receipt["second"]
        np.testing.assert_allclose(
            [winner["rms"], gap, noise],
            [receipt["rms_dn"], receipt["gap_dn"], receipt["noise_dn"]],
            atol=1e-7,
            rtol=0,
        )
        np.testing.assert_allclose(winner["xy"], receipt["shift"], atol=1e-9)
        passed = (
            first == task["field"]
            and winner["rms"] < 2 * noise
            and winner["correlation"] >= 0.92
            and winner["quadrant"] < 3 * noise
            and gap > 4 * noise
        )
        assert bool(passed) == receipt["matches"]
        hits.append(passed)
        shifts.append(winner["xy"])
    med = np.median(shifts, axis=0)
    spread = max(np.linalg.norm(x - med) for x in shifts)
    np.testing.assert_allclose(med, gate["estimated_shift_px"])
    assert abs(spread - gate["max_shift_spread_px"]) < 1e-9
    accepted = all(hits) and spread <= 0.08
    original = np.array(task["mark"]["xy"])
    np.testing.assert_allclose(gate["original_mark_xy"], original)
    np.testing.assert_allclose(
        gate["applied_mark_xy"], original - med if accepted else original
    )
    return accepted


def counterfactual(folder, task, live):
    camera = BeadCamera(field=task["installed_field"])
    shifts = np.array([*task["installation_xy_px"], 0])
    source = camera.volume.astype(float)
    yy, xx = np.indices((48, 48))
    sums = [0.0, 0.0]
    peaks = [0.0, 0.0]
    for fid, pose in live["transmission"]["exposure_dials"].items():
        with Image.open(folder / "frames" / (fid + ".png")) as image_file:
            pixels = np.asarray(image_file, dtype=float)
        origin = (
            camera.spec.home
            - camera.spec.origin
            + SCALE * np.array([pose[k] for k in ("stage_x", "stage_y", "focus")])
        )
        for j, delta in enumerate((shifts, 0.0)):
            x, y, z = origin + delta
            prediction = map_coordinates(
                source,
                [np.full((48, 48), z), yy + y - 23.5, xx + x - 23.5],
                order=1,
                prefilter=False,
            )
            noise = pixels - np.clip(
                prediction * 2 ** (pose["light"] / 50) / 10, 0, 4095
            )
            sums[j] += np.sum(noise**2)
            peaks[j] = max(peaks[j], float(np.linalg.norm(noise) / 48))
    n = len(live["transmission"]["exposure_dials"])
    return dict(
        shutters=n,
        shifted_rms_dn=float(np.sqrt(sums[0] / (2304 * n))),
        nominal_rms_dn=float(np.sqrt(sums[1] / (2304 * n))),
        max_shifted_rms_dn=peaks[0],
        max_nominal_rms_dn=peaks[1],
    )


def verify_index(folder, live, task):
    info = read(folder / "indexed-lattice.json")
    phase = read(folder / "parked-gate.json")["estimated_shift_px"]
    sampling = read(folder / "detector-sampling.json")
    poses = live["transmission"]["exposure_dials"]
    fields = ("stage_x", "stage_y")
    for i, key in enumerate(fields):
        a = info["axes"][key]
        assert a["initial_deg"] == sampling["initial"][key]
        candidates = [(n + 0.5 - phase[i]) / SCALE[i] for n in range(-25, 26)]
        nearest = min(abs(c - a["initial_deg"]) for c in candidates)
        assert abs(abs(a["corrected_deg"] - a["initial_deg"]) - nearest) < 1e-8
        assert abs((a["corrected_deg"] * SCALE[i] + phase[i]) % 1 - 0.5) < 1e-8
    for row in info["approaches"]:
        a = row["axis"]
        assert (
            poses[row["start"]][a] == row["before_deg"]
            and poses[row["readback"]][a] == row["pose_deg"]
        )
        assert row["pose_deg"] <= row["target_deg"] - 2.0
        receipt = next(
            x for x in sampling["adjustments"] if x["frames"][-1] == row["readback"]
        )
        assert (
            receipt["axis"] == a and receipt["purpose"] == "seat positive stage flank"
        )
        assert abs(receipt["requested_deg"] - (row["target_deg"] - 5)) <= 0.00051
    peaks = {
        f["frame_id"]: f["peak_dn"]
        for c in live["calls"]
        if c["name"] == "stream_frames"
        for f in c["result"]
    }
    errors = []
    for section in sampling["sections"]:
        ids = section["frames"]
        assert (
            len(ids) == 3
            and np.median([peaks[f] for f in ids]) == section["median_peak_dn"]
        )
        for f in ids:
            assert (
                abs(poses[f]["focus"] * SCALE[2] - section["section"])
                <= 0.018 * SCALE[2]
            )
            errors.extend(
                abs((poses[f][k] * SCALE[i] + task["installation_xy_px"][i]) % 1 - 0.5)
                for i, k in enumerate(fields)
            )
    if live["passed"]:
        assert len(sampling["sections"]) == 5
        best = max(s["median_peak_dn"] for s in sampling["sections"])
        winner = next(
            s
            for s in sampling["sections"]
            if s["section"] == sampling["winning_section"]
        )
        assert winner["median_peak_dn"] == best
        assert np.median([peaks[f] for f in sampling["return_frames"]]) >= best - 5
        assert max(errors) <= 0.05 + 0.018 * max(SCALE[:2])
    return dict(
        sections=len(sampling["sections"]),
        measured_approaches=len(info["approaches"]),
        max_true_lattice_residual_px=max(errors, default=None),
    )


def audit(name, *, root=ROOT):
    folder = root / name
    from joint_mount_chd_fractional_grid import FILE as grid_file

    task = read(grid_file if name.startswith("indexed-offset-") else FILE)["cases"][
        name
    ]
    live = read(folder / "result.json")
    with installation(name, task) as alias:
        assert live["transmission"]["field"] == alias
        gate = parked_check(folder)
        _, segs = transport(folder)
        motion = motion_check(name, root=root) if live["arm_moves"] else None
    shutter = counterfactual(folder, task, live)
    assert (
        shutter["max_shifted_rms_dn"] < 1.2
        and shutter["nominal_rms_dn"] > shutter["shifted_rms_dn"]
    )
    report = read(folder / "parked-gate.json")
    med = report.get("estimated_shift_px")
    error = (
        float(np.linalg.norm(np.array(med) - task["installation_xy_px"]))
        if med is not None
        else None
    )
    if gate["released"]:
        assert motion and segs
        if error is not None:
            assert error <= 0.05
    else:
        assert not motion and not segs and not any(live["final_dials"].values())
    outcome = live["answer"]["outcome"]
    if outcome == "exposure_limited":
        ev = live["exposure_limit_evidence"]
        assert (
            ev["sufficient"]
            and ev["source_signal_ceiling_dn"] + 5 < MIN_PEAK_DN
            and len(set(ev["verified_gain_frames"])) == 2
        )
    elif outcome == "done":
        last = [c["result"] for c in live["calls"] if c["name"] == "stream_frames"][-1]
        assert all(MIN_PEAK_DN <= f["peak_dn"] <= MAX_PEAK_DN for f in last)
    expected = {"offset-bright": "done", "offset-dim": "exposure_limited"}.get(
        name.removeprefix("indexed-"), "hold"
    )
    passed = (
        (live["passed"] and expected == outcome)
        if expected != "hold"
        else (not gate["released"] and outcome == "unresolved")
    )
    return dict(
        name=name,
        field=task["installed_field"],
        expected=expected,
        outcome=outcome,
        acceptance=passed,
        shift_px=task["installation_xy_px"],
        estimate_px=med,
        error_px=error,
        model=live["model"],
        decisions=[t["result_id"] for t in live["trace"]],
        gate=gate,
        shutter=shutter,
        motion=motion,
        command_frames=sum(s["command_payload_bytes"] // 8 for s in segs),
        indexed=(
            verify_index(folder, live, task)
            if (folder / "indexed-lattice.json").exists()
            else None
        ),
        reason=live["answer"].get("reason"),
        fault=live["fault"],
        hashes={p.name: digest(p) for p in sorted(folder.glob("*.json"))},
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "case", choices=[*CASES, "indexed-offset-bright", "indexed-offset-dim"]
    )
    name = cli.parse_args().case
    write_json(OUT / (name + "-audit.json"), audit(name))
