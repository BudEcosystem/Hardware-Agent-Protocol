"""Evaluate the earlier scanner route against the revised pickup arm's actual CAD surfaces."""

import argparse
import hashlib
from pathlib import Path

import numpy as np
from assembly_scan.scan_motion.carriage_camera_batch import set_views
from assembly_scan.scan_motion.carriage_camera_installation import install
from assembly_scan.scan_motion.carriage_camera_release import (
    HEAD,
    digest,
    repeat_clearance,
)
from assembly_scan.scan_motion.carriage_camera_trial import Bench
from assembly_scan.scan_motion.carriage_rail_survey import OUT, read, save
from assembly_scan.scan_motion.carriage_resurvey_images import masters
from assembly_scan.washer_edge import angular_coverage
from kit import Layout


def build_scene(source, folder, layout, out, *, replacements=None):
    with np.load(source) as f:
        scene = {k: f[k] for k in f if not k.startswith("Rack ")}
        rack_names = {
            k.removesuffix(" vertices")
            for k in f
            if k.startswith("Rack ") and k.endswith(" vertices")
        }
    poses = read(folder / "placement.json")
    with np.load(folder / "mesh.npz") as meshes:
        for i, (kind, _) in enumerate(layout.modules, 1):
            label = f"Rack {i:02d} {kind}"
            if label not in rack_names:
                raise ValueError("scanner fixture differs from configured arm")
            vertices = []
            faces = []
            offset = 0
            for name, shape, matrix in poses:
                # Every intermodule screw is retained by its receiving module.
                if not (
                    name.startswith(f"{i:02d}-{kind}-")
                    or name.startswith(f"seam-{i - 1}-")
                ):
                    continue
                m = np.array(matrix)
                if replacements is not None and name in replacements:
                    points,triangles=replacements[name]
                else:
                    points,triangles=meshes[shape+" vertices"],meshes[shape+" faces"]
                v = points @ m[:3, :3].T + m[:3, 3]
                faces.append(triangles + offset)
                vertices.append(v)
                offset += len(v)
            scene[label + " vertices"] = np.concatenate(vertices).astype("f")
            scene[label + " faces"] = np.concatenate(faces).astype(np.int32)
    if len(rack_names) != len(layout.modules):
        raise ValueError("unexpected rack solids")
    np.savez_compressed(out, **scene)


def run(source, folder, out):
    layout = Layout.read(folder / "layout.json")
    out.mkdir(parents=True, exist_ok=True)
    mesh = out / "scene.npz"
    build_scene(source, folder, layout, mesh)
    batch = OUT / "acquisition"
    if digest(source) != read(batch / "enrollment.json")["scene"]:
        raise ValueError("scanner source mesh differs")
    screen_scene(layout, mesh, batch, out)


def screen_scene(layout, mesh, batch, out):
    bench = Bench(mesh, HEAD)
    install(bench, read(batch / "fixture.json"), batch)
    plan = read(batch / "program.json")
    set_views(bench, plan["selected"])
    poses = np.load(batch / "positions.npy", mmap_mode="r")
    try:
        clearance = repeat_clearance(bench.bounds, poses, partitions=17)
    except ValueError as exc:
        clearance = dict(refused=str(exc))
    save(out / "clearance.json", clearance)
    frames = out / "frames"
    frames.mkdir(exist_ok=True)
    records = {}
    failures = {}
    shutters = read(batch / "motion.json")["shutters"]
    for s in shutters:
        site = s["site"]
        name = site.removesuffix("/tip").removesuffix("/end")
        try:
            r, raw = bench.image(name, plan["cameras"][site], s, records.get(name))
        except (ValueError, KeyError) as exc:
            failures[site] = str(exc)
            continue
        file = site.replace("/", "-") + ".range"
        (frames / file).write_bytes(raw)
        records[site] = dict(**r, file=file, sha256=hashlib.sha256(raw).hexdigest())
    save(frames / "observations.json", list(records.values()))
    statuses = {}
    for i in range(1, len(layout.modules)):
        for j in range(1, 5):
            n = f"{i}-{j}"
            try:
                for tail in ("", "/tip"):
                    angular_coverage(
                        [records[f"{n}/side-{s}{tail}"]["edge"] for s in (1, 2)]
                    )
                statuses[n] = f"{n}/socket" in records
            except (KeyError, ValueError):
                statuses[n] = False
    checks = {phase: masters(frames, records, phase) for phase in ("start", "end")}
    save(
        out / "screen.json",
        dict(
            assembly=layout.identity,
            scene_sha256=digest(mesh),
            source_program_sha256=digest(batch / "program.json"),
            input_trajectory_sha256=digest(batch / "positions.npy"),
            shutters=len(shutters),
            images=len(records),
            complete_stations=sum(statuses.values()),
            incomplete_stations=[k for k, v in statuses.items() if not v],
            failures=failures,
            clearance=clearance,
            masters=checks,
        ),
    )


def readback(folder):
    out = folder / "scanner-route"
    layout = Layout.read(folder / "layout.json")
    verify_scene(layout, out / "scene.npz", OUT / "acquisition", out)


def verify_scene(layout, mesh, batch, out):
    frames = out / "frames"
    screen = read(out / "screen.json")
    if (
        screen["assembly"] != layout.identity
        or screen["scene_sha256"] != digest(mesh)
        or screen["input_trajectory_sha256"] != digest(batch / "positions.npy")
        or screen["source_program_sha256"] != digest(batch / "program.json")
    ):
        raise ValueError("scanner inputs differ from the recorded route")
    plan = read(batch / "program.json")
    bench = Bench(mesh, HEAD)
    install(bench, read(batch / "fixture.json"), batch)
    set_views(bench, plan["selected"])
    records = {r["site"]: r for r in read(frames / "observations.json")}
    old = {r["site"]: r for r in read(batch / "frames/observations.json")}
    previous = {}
    changed = 0
    errors = []
    for shutter in read(batch / "motion.json")["shutters"]:
        site = shutter["site"]
        name = site.removesuffix("/tip").removesuffix("/end")
        if site in screen["failures"]:
            if site in records:
                raise ValueError("inconsistent shutter outcome")
            continue
        row = records[site]
        path = frames / row["file"]
        if digest(path) != row["sha256"]:
            raise ValueError("range pixels changed")
        measured, _ = bench.image(
            name,
            plan["cameras"][site],
            shutter,
            previous.get(name),
            observed_bytes=path.read_bytes(),
        )
        if measured != {k: v for k, v in row.items() if k not in ("sha256", "file")}:
            raise ValueError("reprocessed camera observation differs")
        previous[site] = measured
        changed += row["sha256"] != old[site]["sha256"]
        errors.append(row["target_error_mm"] * 1000)
    if (
        len(records) != len(previous)
        or len(previous) + len(screen["failures"]) != screen["shutters"]
    ):
        raise ValueError("incomplete range replay")
    save(
        out / "readback.json",
        dict(
            assembly=layout.identity,
            replayed_native_frames=len(previous),
            changed_images_against_historical_build=changed,
            max_target_error_um=max(errors),
            failed_shutters=screen["failures"],
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--readback", action="store_true")
    a = p.parse_args()
    if a.readback:
        readback(a.folder)
    else:
        run(a.source, a.folder, a.folder / "scanner-route")
