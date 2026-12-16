"""Render all revised-arm shutter poses after replacing one enclosed post with a short specimen."""

import numpy as np

from assembly_scan.scan_motion.carriage_camera_release import HEAD, digest
from assembly_scan.scan_motion.carriage_camera_batch import set_views
from assembly_scan.scan_motion.carriage_camera_installation import install
from assembly_scan.scan_motion.carriage_camera_trial import Bench
from joint_mount_commission import BUILD, OUT, read, save
from joint_mount_scanner import build_scene
from kit import Layout


def run():
    depth = BUILD / "depth-check"
    batch = OUT / "acquisition"
    specimen = read(depth / "fit.json")
    source = BUILD / "scanner-route/scene.npz"
    mesh = depth / "short-scene.npz"
    layout = Layout.read(BUILD / "layout.json")
    with np.load(depth / "short-specimen.npz") as f:
        replacement = {specimen["instance"]: (f["vertices"], f["faces"])}
        build_scene(source, BUILD, layout, mesh, replacements=replacement)
    with np.load(source) as a, np.load(mesh) as b:
        changed = sorted(k for k in a if not np.array_equal(a[k], b[k]))
    if changed != ["Rack 01 joint faces", "Rack 01 joint vertices"]:
        raise ValueError("wrong specimen substitution")
    bench = Bench(mesh, HEAD)
    install(bench, read(batch / "fixture.json"), batch)
    plan = read(batch / "program.json")
    set_views(bench, plan["selected"])
    baseline = read(batch / "frames/observations.json")
    shutters = read(batch / "motion.json")["shutters"]
    observations = {}
    differences = []
    failed = {}
    for row, s in zip(baseline, shutters, strict=True):
        n = s["site"]
        site = n.removesuffix("/tip").removesuffix("/end")
        if n != row["site"]:
            raise ValueError("exposures differ")
        try:
            r, raw = bench.image(site, plan["cameras"][n], s, observations.get(site))
        except ValueError as exc:
            failed[n] = str(exc)
            continue
        observations[n] = r
        if raw != (batch / "frames" / row["file"]).read_bytes():
            differences.append(n)
    save(
        depth / "visibility.json",
        dict(
            assembly=layout.identity,
            enrollment=digest(batch / "enrollment.json"),
            replaced=specimen["instance"],
            normal_depth_mm=specimen["nominal"]["depth_mm"],
            short_depth_mm=specimen["short"]["depth_mm"],
            normal_scene_sha256=digest(source),
            short_scene_sha256=digest(mesh),
            changed_mesh_arrays=changed,
            shutters=len(shutters),
            compared_images=len(observations),
            pixel_differences=differences,
            failed_measurements=failed,
        ),
    )


if __name__ == "__main__":
    run()
