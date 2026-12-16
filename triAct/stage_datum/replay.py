"""Replay archived pixels and verify the preserved measurement under its original registration."""

from pathlib import Path
from zipfile import ZipFile
import hashlib, json, math
import numpy as np
from .vision import decode
from .reader import canonical, sha, validate


def verify_archive(path, expected=None):
    path = Path(path)
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    with ZipFile(path) as z:
        if sorted(z.namelist()) != [
            "first.jpg",
            "measurement.json",
            "second.jpg",
        ] or any(a.file_size > 32_000_000 for a in z.infolist()):
            raise ValueError("Unexpected archive members or sizes.")
        rec = json.loads(z.read("measurement.json"))
        p = rec["registration"]
        validate(p)
        if sha(canonical(p)) != rec["calibration_id"] or [
            rec["source"],
            rec["mount_id"],
            rec["reader_uid"],
        ] != [p["source"], p["mount_id"], p["reader_uid"]]:
            raise ValueError("Wrong image calibration or physical attachment.")
        xy = []
        times = []
        if (
            len(rec["exposures"]) != 2
            or len(rec["transport"]["buffers"]) != 2
            or len(rec["measurements"]) != 2
        ):
            raise ValueError("Archive missing one original exposure.")
        for i, name in enumerate(("first.jpg", "second.jpg")):
            raw = z.read(name)
            m = decode(raw, p)
            xy.append([m["x_mm"], m["y_mm"]])
            buf = rec["transport"]["buffers"][i]
            times.append(buf["timestamp_ns"])
            if sha(raw) != buf["jpeg_sha256"] or rec["exposures"][i] != dict(
                file=name, sha256=sha(raw), width=p["shape"][1], height=p["shape"][0]
            ):
                raise ValueError(
                    "Native camera exposure identity differs from archive."
                )
            s = rec["measurements"][i]
            if (
                set(s) != set(m)
                or any(
                    not np.allclose(s[k], m[k], rtol=0, atol=1e-7)
                    for k in m
                    if k != "corners_px"
                )
                or set(s["corners_px"]) != set(m["corners_px"])
                or any(
                    not np.allclose(v, s["corners_px"][k], rtol=0, atol=1e-5)
                    for k, v in m["corners_px"].items()
                )
            ):
                raise ValueError(
                    "Archived optical measurement is not reproduced by its original exposure."
                )
        separation = float(np.linalg.norm(np.subtract(*xy)))
        if (
            not rec["started_monotonic_ns"]
            <= times[0]
            < times[1]
            <= rec["finished_monotonic_ns"]
            or rec["exposures"][0]["sha256"] == rec["exposures"][1]["sha256"]
            or separation > p["repeat_mm"]
            or not math.isclose(separation, rec["pair_separation_mm"], abs_tol=1e-7)
            or not np.allclose(xy[-1], [rec["x_mm"], rec["y_mm"]], rtol=0, atol=1e-7)
            or p["radial_bound_mm"] != rec["uncertainty_mm"]
        ):
            raise ValueError("Invalid source time, position, or uncertainty.")
    public = {
        k: v
        for k, v in rec.items()
        if k not in ("measurements", "registration", "transport", "pair_separation_mm")
    }
    public["sample_sha256"] = digest
    if expected is not None and any(public[k] != expected.get(k) for k in public):
        raise ValueError("Receipt and archived acquisition disagree.")
    return public
