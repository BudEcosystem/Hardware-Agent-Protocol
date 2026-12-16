"""Check every commanded scanner segment and repair free transfers against CHD surfaces."""

from shutil import copyfile
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
import json
import numpy as np
from assembly_scan.scan_motion.carriage_camera_batch import set_views
from assembly_scan.scan_motion.carriage_camera_installation import install
from assembly_scan.scan_motion.carriage_camera_release import HEAD, save
from assembly_scan.scan_motion.carriage_camera_route import check_cycles
from assembly_scan.scan_motion.carriage_camera_trial import Bench
from joint_mount_chd_commission import MESH, SIM
from joint_mount_chd_layout import digest
from joint_mount_guide_enrollment import DEST


def init(plan_file):
    global bounds, plan, bench
    a = DEST / "acquisition"
    b = Bench(MESH, HEAD)
    install(b, json.loads((a / "fixture.json").read_bytes()), a)
    plan = json.loads(plan_file.read_bytes())
    set_views(b, plan["selected"])
    bounds = b.bounds
    bench = b


def evaluate(i):
    rows = plan["waypoints"]
    a, b = (np.array(row["x"]) for row in rows[i : i + 2])
    if bounds.segment(a, b):
        return i, []
    if rows[i]["shutter"] or rows[i + 1]["shutter"]:
        raise ValueError(f"loaded camera cycle needs a new view at {i}")
    middle = (a + b) / 2
    for offset_mm in (8, 16, 32, 64, 100):
        for axis in range(3):
            for sign in (1, -1):
                via = middle.copy()
                via[axis] += sign * offset_mm / 1000
                if bounds.segment(a, via) and bounds.segment(via, b):
                    return i, [via.tolist()]
    raise ValueError(f"no checked transfer detour at {i}")


def recover_socket(site):
    from scipy.spatial.transform import Rotation
    from assembly_scan.edge_fixture import Scene
    from assembly_scan.scan_motion.carriage_camera_survey import front_pose
    from assembly_scan.scan_motion.carriage_camera_recovery import recover_candidates
    from assembly_scan.scan_motion.carriage_orbit import gravity_solutions
    from assembly_scan.scan_motion.carriage_gimbal import B
    from assembly_scan.scan_motion.carriage_resurvey import settings, measure, key

    bench.rail_state = (
        None  # The replacement route gets its own rail survey after planning.
    )
    label, _ = site.split("/")
    service = json.loads((SIM / "service.json").read_bytes())
    seam, k = map(int, label.split("-"))
    station = next(
        r for r in service["stations"] if (r["seam"], r["station"]) == (seam, k)
    )
    previous = json.loads((SIM / "scanner/service-views.json").read_bytes())
    prior = next(r for r in previous["stations"] if r["station"] == label)
    frame = bench.frames[seam]
    optics = Scene([bench.fixed])
    options = []
    dirs = set()
    for setting, (eye, basis) in settings(frame, station, prior):
        if setting[0] != "socket":
            continue
        try:
            measure(optics, eye, basis, frame, k, setting)
        except ValueError:
            continue
        goal = dict(
            xyz_mm=eye.tolist(),
            quaternion=Rotation.from_matrix(basis).as_quat().tolist(),
        )
        options.append((setting, goal))
        dirs.update(
            key((B.T @ front_pose(goal, f)[0])[2]) for f in bench.faces.values()
        )
    folder = SIM / "scanner" / site.replace("/", "-")
    (folder / "frames").mkdir(parents=True, exist_ok=True)
    if (folder / "selected.json").exists():
        selected = json.loads((folder / "selected.json").read_bytes())
        if selected["scene_sha256"] == digest(MESH):
            return selected["pose"]
    print("surveying optical socket poses", site, len(options), len(dirs), flush=True)
    bank = {}
    directions = sorted(dirs)
    for start in range(0, len(directions), 48):
        block = directions[start : start + 48]
        bank.update(
            zip(
                block,
                gravity_solutions(bench.machine.layout, np.array(block)),
                strict=True,
            )
        )
    result = recover_candidates(bench, bank, {}, folder, site, options)
    if result["selected"] is None:
        raise ValueError(f"no measured alternative for {site}: {result}")
    selected = result["selected"]
    save(folder / "selected.json", dict(scene_sha256=digest(MESH), pose=selected))
    return selected


def change_obstructed_cycles(raw):
    from assembly_scan.scan_motion.carriage import solve_attitude
    from assembly_scan.scan_motion.carriage_camera_survey import front_pose

    replaced = []
    rng = np.random.default_rng(1732)
    way = raw["waypoints"]
    for i, w in enumerate(way):
        site = w["shutter"]
        if not site or site.endswith(("/tip", "/end")):
            continue
        row = raw["selected"][site]
        at = np.array(row["x"])
        side = "/side-" in site
        last = i + (3 if side else 1)
        original = [np.array(w["x"]) for w in way[i - 1 : last + 1]]
        if all(bounds.segment(a, b) for a, b in zip(original, original[1:])):
            continue
        cam = row["camera"]
        flange, eye = front_pose(row["goal"], bench.faces[cam])
        mount = bench.machine.split(at)[-1]
        seeds = at[5:] + np.deg2rad(rng.normal(0, 29, (128, len(at) - 5)))
        qs, _, errors = solve_attitude(
            bench.machine.layout,
            seeds,
            np.repeat((mount.T @ flange)[None], len(seeds), axis=0),
        )
        for j in np.argsort(np.linalg.norm(qs - at[5:], axis=1)):
            if errors[j] > 1e-6:
                continue
            trial = at.copy()
            trial[5:] = qs[j]
            bench.machine.statics(trial)
            trial[:3] += eye / 1000 - bench.machine.d.site("arm-work_point").xpos
            try:
                cycle, goals = bench.sequence(site, cam, trial)
            except ValueError:
                continue
            points = [v["x"] for v in cycle]
            if all(bounds.segment(a, b) for a, b in zip(points, points[1:])):
                for old, point in zip(way[i - 1 : last + 1], points, strict=True):
                    old["x"] = point.tolist()
                row["x"] = trial.tolist()
                raw["goals"].update(goals)
                replaced.append(site)
                print("replaced obstructed cycle", site, flush=True)
                break
        else:
            if side:
                raise ValueError(f"no cleared same-camera inspection pose at {site}")
            selected = recover_socket(site)
            for field in ("camera", "setting", "goal", "x"):
                row[field] = selected[field]
            set_views(bench, {site: row})
            cycle, goals = bench.sequence(site, row["camera"], np.array(row["x"]))
            for old, point in zip(way[i - 1 : last + 1], cycle, strict=True):
                old["x"] = point["x"].tolist()
            raw["goals"].update(goals)
            raw["cameras"][site] = row["camera"]
            replaced.append(site)
            print("recovered socket", site, row["setting"], row["camera"], flush=True)
    return replaced


def repair():
    from assembly_scan.scan_motion.carriage_rail_survey import REFERENCE, prepare

    folder = SIM / "scanner"
    init(REFERENCE)
    original = json.loads(REFERENCE.read_bytes())
    new_cycles = change_obstructed_cycles(original)
    work = folder / "reference-with-poses.json"
    save(work, original)
    way = original["waypoints"]
    with ProcessPoolExecutor(
        max_workers=4,
        mp_context=get_context("fork"),
        initializer=init,
        initargs=(work,),
    ) as pool:
        fixes = {
            i: pts
            for i, pts in pool.map(evaluate, range(len(way) - 1), chunksize=4)
            if pts
        }
    changed = []
    for i, row in enumerate(way):
        changed.append(row)
        changed.extend(dict(x=x, shutter=None) for x in fixes.get(i, []))
    original["waypoints"] = changed
    check_cycles(original)
    corrected = folder / "route-reference.json"
    save(corrected, original)
    fingerprint = digest(corrected)
    registered = REFERENCE.parent.parent / "enrolled" / (fingerprint + ".json")
    registered.parent.mkdir(exist_ok=True)
    copyfile(corrected, registered)
    plant = json.loads((DEST / "acquisition/rail-plant.json").read_bytes())
    prepare(MESH, folder / "rail", registered, installed_plant=plant)
    program = folder / "rail/program.json"
    save(
        folder / "route-repair.json",
        dict(
            scene_sha256=digest(MESH),
            source=digest(DEST / "acquisition/program.json"),
            program=digest(program),
            reference=fingerprint,
            original_segments=len(way) - 1,
            added_waypoints=fixes,
            reposed_sites=new_cycles,
        ),
    )
    print(
        "checked scanner transfers", len(way) - 1, "repaired", sorted(fixes), flush=True
    )


if __name__ == "__main__":
    repair()
