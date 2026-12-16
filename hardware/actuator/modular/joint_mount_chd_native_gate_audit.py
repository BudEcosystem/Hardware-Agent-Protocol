"""Independent least-squares reconstruction of the native parked-image authorization."""

from itertools import combinations, product
import numpy as np
from joint_mount_chd_parked_audit import image
from joint_mount_chd_strip_audit import ROOT


def verify_native(folder, report, spec):
    shots = [
        image(folder, f, expected["sha256"])
        for f, expected in zip(report["frames"], _parked_frames(folder), strict=True)
    ]
    expected_results = []
    refs = {}
    for label, entry in spec["gallery"].items():
        frames = [image(ROOT / entry["run"], f, h) for f, h in entry["files"].items()]
        calibration = np.median(
            [
                np.linalg.norm((x - y)[4:44, 4:44]) / 40
                for x, y in combinations(frames, 2)
            ]
        )
        refs[label] = (np.median(frames, axis=0), calibration)
    for a, receipt, coarse in zip(
        shots, report["native_shutters"], report["shutters"], strict=True
    ):
        y = a[4:44, 4:44].ravel()
        fits = {}
        for label, (reference, _) in refs.items():
            options = []
            for dx, dy in product((-1, 0, 1), repeat=2):
                x = reference[4 + dy : 44 + dy, 4 + dx : 44 + dx].ravel()
                centered = x - x.mean()
                scale = float(
                    np.clip(
                        np.linalg.lstsq(centered[:, None], y - y.mean(), rcond=None)[0][
                            0
                        ],
                        0.9,
                        1.1,
                    )
                )
                bias = float(np.clip(np.mean(y - scale * x), -2, 2))
                delta = (y - scale * x - bias).reshape(40, 40)
                quarter = max(
                    np.linalg.norm(tile) / 20
                    for half in np.vsplit(delta, 2)
                    for tile in np.hsplit(half, 2)
                )
                options.append(
                    (np.linalg.norm(delta) / 40, quarter, dx, dy, scale, bias)
                )
            err, quarter, dx, dy, scale, bias = min(options)
            row = receipt["fits"][label]
            np.testing.assert_allclose(
                [err, quarter, scale, bias],
                [row[k] for k in ("rms_dn", "worst_quadrant_dn", "gain", "offset_dn")],
                atol=1e-10,
                rtol=0,
            )
            assert row["shift"] == [dx, dy]
            fits[label] = (err, quarter)
        first, second = sorted(fits, key=lambda k: fits[k][0])[:2]
        assert [first, second] == [receipt["best"], receipt["second"]]
        gap = fits[second][0] - fits[first][0]
        noise = refs[first][1]
        np.testing.assert_allclose(
            [gap, noise], [receipt["gap_dn"], receipt["noise_dn"]], rtol=0, atol=1e-10
        )
        passed = (
            first == report["required"]
            and fits[first][0] < 2 * noise
            and fits[first][1] < 3 * noise
            and gap > 4 * noise
        )
        assert passed == receipt["matches"]
        expected_results.append(
            passed
            and coarse["best"] == report["required"]
            and coarse["scores"][coarse["best"]] >= 0.92
        )
    return all(expected_results)


def _parked_frames(folder):
    from joint_mount_chd_strip_audit import read

    calls = read(folder / "result.json")["calls"]
    return next(c["result"] for c in calls if c["name"] == "stream_frames")
