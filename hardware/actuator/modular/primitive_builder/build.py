"""Build a TA90-A arm from its ordered primitives and local joint angles."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import cadquery as cq
import numpy as np
from OCP.gp import gp_Trsf

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "lib")]
from kit import LINK_MM, REVISION, unique_fields, transform  # noqa: E402
from chd_primitive_placement import moving_joint_part, placement  # noqa: E402
from chd_face_cad import link  # noqa: E402
from link_lengths import Chain, link_family  # noqa: E402
from kinematics import differential  # noqa: E402

MODELS = ("CHD-20-100", "CHD-25-100")


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique_fields)


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def table(path, header, rows):
    with path.open("w", newline="") as stream:
        w = csv.writer(stream)
        w.writerow(header)
        w.writerows(rows)


def loc(matrix):
    t = gp_Trsf()
    t.SetValues(*np.array(matrix)[:3].ravel().tolist())
    return cq.Location(t)


def stock_parts(family):
    path = HERE / "stock" / (family + ".step")
    parts = {}
    for shape, label, where, _ in cq.Assembly.load(str(path)):
        name = label.rsplit("/", 1)[-1]
        if family in ("link", "elbow") and name == family + "-key":
            name = "key"
        if len(shape.Solids()) != 1 or name in parts:
            raise ValueError(f"Invalid stock part {family}/{name}")
        parts[name] = shape.moved(where)
    return parts


def purchase(family, name):
    if family in MODELS:
        if name in ("CHD-housing-envelope", "CHD-rotor-envelope"):
            return family, "drive"
        fixed = {
            "rear-plate": "Rear plate",
            "joint-key": "Clock pin",
            "stator-carrier": "Stator carrier",
            "rotor-adapter": "Rotor adapter",
        }
        if name in fixed:
            return fixed[name], name
        prefix, index = name.rsplit("-", 1)
        item = {
            "post": "Post",
            "rear-screw": "Rear M6 screw",
            "rear-washer": "Rear washer",
            "stator-screw": "Stator screw",
            "rotor-screw": "Rotor screw",
        }[prefix]
        return item, name
    return {
        "key": "Passive clock pin",
        "elbow": "Right angle elbow",
        "link": "Straight link",
        "screw": "Seam screw",
        "washer": "Seam washer",
    }[name], name


def inspect_between_stations(parts):
    # Reject separated world bounding boxes before the exact solid intersection.
    # Same-station internal stock geometry is outside this inter-station check.
    groups = {}
    for name, (station, shape, _) in parts.items():
        groups.setdefault(station, []).append((name, shape))
    candidates = 0
    ignored_threads = 0

    def box(shape):
        b = shape.BoundingBox()
        return np.array([b.xmin, b.ymin, b.zmin]), np.array([b.xmax, b.ymax, b.zmax])

    boxes = {n: box(s) for group in groups.values() for n, s in group}

    def disjoint(a, b):
        return np.any(np.minimum(a[1], b[1]) - np.maximum(a[0], b[0]) < 1e-6)

    bounds = {
        i: (
            np.min([boxes[n][0] for n, _ in seq], axis=0),
            np.max([boxes[n][1] for n, _ in seq], axis=0),
        )
        for i, seq in groups.items()
    }
    for i, left in groups.items():
        for j, right in groups.items():
            if j <= i or disjoint(bounds[i], bounds[j]):
                continue
            for a, sa in left:
                for b, sb in right:
                    if disjoint(boxes[a], boxes[b]):
                        continue
                    if (
                        j == i + 1
                        and b.startswith(f"seam-{i}-")
                        and b.endswith("-screw")
                        and a.split("-", 2)[-1] in ("rotor-adapter", "link", "elbow")
                    ):
                        # Major-diameter screw shank enters the directly tapped upstream
                        # output face. Cross-station location is fixed by the shared datum.
                        ignored_threads += 1
                        continue
                    candidates += 1
                    volume = sa.intersect(sb).Volume()
                    if volume > 1e-4:
                        raise ValueError(
                            f"Interference between {a} and {b}: {volume:.5f} mm³"
                        )
    return dict(
        cross_station_boolean_checks=candidates,
        nominal_thread_pairs_exempt=ignored_threads,
    )


def build(recipe_path, out, blender=None):
    recipe = read(recipe_path)
    if (
        set(recipe) - {"link_lengths_mm"}
        != {"revision", "modules", "joint_models", "pose_deg"}
        or recipe["revision"] != REVISION
    ):
        raise ValueError("Expected TA90-A revision, modules, joint_models and pose_deg")
    layout = Chain(recipe["modules"], recipe.get("link_lengths_mm", Ellipsis))
    models, pose = recipe["joint_models"], recipe["pose_deg"]
    if (
        not isinstance(models, list)
        or len(models) != layout.axes
        or any(m not in MODELS for m in models)
    ):
        raise ValueError("Supply one supported actuator model per joint")
    if not isinstance(pose, list):
        raise ValueError("pose_deg must be a list of joint angles")
    frames, tcp = layout.frames(pose)
    if out.exists():
        raise FileExistsError(out)
    stock = {}
    for family in sorted(
        set(models) | {k for k, _ in layout.modules if k != "joint"} | {"seam"}
    ):
        stock.update({family + "/" + n: s for n, s in stock_parts(family).items()})
    custom = {}
    for length in set(layout.lengths) - {None, LINK_MM}:
        family = link_family(length)
        body = link(length)
        expected_volume = stock["link/link"].Volume() + np.pi * (22**2 - 16**2) * (
            length - LINK_MM
        )
        if (
            not body.isValid()
            or len(body.Solids()) != 1
            or abs(body.Volume() - expected_volume) > 1e-3
        ):
            raise ValueError(f"Link {length} lost material outside its straight tube")
        stock[family + "/link"] = body
        stock[family + "/key"] = stock["link/key"].translate((0, 0, length - LINK_MM))
        custom[family] = length
    model_iter = iter(models)
    families = [
        (
            next(model_iter)
            if kind == "joint"
            else link_family(length) if kind == "link" else kind
        )
        for (kind, _), length in zip(layout.modules, layout.lengths, strict=True)
    ]
    placements = placement(layout, pose, stock, station_families=families)["assembled"]
    parts = {}
    physical = {}
    crosswalk = []
    for name, key, matrix in placements:
        family, piece = key.split("/")
        station = int(name.split("-")[1]) + 1 if family == "seam" else int(name[:2])
        item, local = purchase(family, piece)
        if family in custom and piece == "link":
            item = f"Straight link ({custom[family]} mm)"
        group = family if family in MODELS else "Shared"
        ident = name if family == "seam" else f"{station:02}-{local}"
        physical[ident] = (group, item)
        crosswalk.append((name, station, ident, group, item))
        parts[name] = (station, stock[key].moved(loc(matrix)), matrix)
    checks = inspect_between_stations(parts)
    groups = {}
    for item in physical.values():
        groups[item] = groups.get(item, 0) + 1
    specifications = {
        ("Shared", item): spec
        for item, spec in {
            "Straight link": "130 mm face spacing",
            "Right angle elbow": "76 mm offset in X and Z, right-angle output",
            "Passive clock pin": "Diamond locator; one per passive output",
            "Seam screw": "M6 × 20 flanged button head; verify seating and preload",
            "Seam washer": "M6 flat washer, nominal 12 mm OD × 1.6 mm",
        }.items()
    }
    for length in custom.values():
        specifications[("Shared", f"Straight link ({length} mm)")] = (
            f"{length} mm face spacing; separate part STEP and nominal dimensions in link-details.csv"
        )
    for model in set(models):
        with (HERE / "stock" / (model + ".csv")).open() as f:
            catalog = list(csv.DictReader(f))
        specifications.update({(model, r["Item"]): r["Specification"] for r in catalog})
        planned = {
            r["Item"]: int(r["Per rotary joint"]) * models.count(model) for r in catalog
        }
        counted = {item: v for (g, item), v in groups.items() if g == model}
        if counted != planned:
            raise ValueError(f"{model} stock differs from its purchasing BOM")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as scratch:
        tmp = Path(scratch)
        dest = tmp / "result"
        dest.mkdir()
        if custom:
            (dest / "custom-parts").mkdir()
            rows = []
            for family, length in sorted(custom.items()):
                path = dest / "custom-parts" / (family + ".step")
                cq.exporters.export(stock[family + "/link"], str(path))
                rows.append(
                    (
                        family,
                        length,
                        length - 20,
                        44,
                        32,
                        stock[family + "/link"].Volume(),
                        layout.lengths.count(length),
                    )
                )
            table(
                dest / "link-details.csv",
                (
                    "part",
                    "face spacing mm",
                    "clear tube length mm",
                    "tube OD mm",
                    "tube ID mm",
                    "body volume mm3",
                    "quantity",
                ),
                rows,
            )
        assembly = cq.Assembly(name="Configured TriAct structure")
        for name, key, matrix in placements:
            assembly.add(stock[key], name=name, loc=loc(matrix))
        assembly.export(str(dest / "structure.step"))
        table(
            dest / "parts.csv",
            ("group", "item", "quantity", "specification"),
            [
                (g, item, n, specifications[(g, item)])
                for (g, item), n in sorted(groups.items())
            ],
        )
        table(
            dest / "solid-to-piece.csv",
            ("STEP name", "station", "piece ID", "group", "item"),
            crosswalk,
        )
        stations = []
        for i, ((kind, clock), frame) in enumerate(
            zip(layout.modules, frames, strict=True)
        ):
            f = frame @ layout.exit(i)
            following = frames[i + 1] if i + 1 < len(frames) else tcp
            # Save the keyed input and the articulated output before the next local clock.
            if kind == "joint":
                f = f @ transform(
                    roll_z=pose[sum(k == "joint" for k, _ in layout.modules[:i])]
                )
            np.testing.assert_allclose(f[:3, 3], following[:3, 3], atol=1e-9)
            stations.append(
                dict(
                    station=i + 1,
                    primitive=kind,
                    incoming_clock_deg=90 * clock,
                    input_mm=frame.tolist(),
                    output_mm=f.tolist(),
                )
            )
        save(dest / "frames.json", dict(stations=stations, flange_mm=tcp.tolist()))
        save(dest / "recipe.json", recipe)
        save(dest / "kinematics.json", differential(layout, pose, verify=True))
        save(
            dest / "build.json",
            dict(
                stations=len(frames),
                drives=layout.axes,
                solids=len(parts),
                physical_pieces=len(physical),
                cross_station_check="single configured pose",
                **checks,
                structure_sha256=sha256(
                    (dest / "structure.step").read_bytes()
                ).hexdigest(),
            ),
        )
        if blender:
            meshes = {}
            for key, s in stock.items():
                v, f = s.tessellate(0.08, 0.15)
                meshes[key + " V"] = np.array([p.toTuple() for p in v])
                meshes[key + " F"] = np.array(f)
            np.savez_compressed(tmp / "mesh.npz", **meshes)
            save(
                tmp / "scene.json",
                dict(
                    placements=placements,
                    rotating_keys=[
                        key
                        for key in stock
                        if key.split("/")[0] in MODELS
                        and moving_joint_part(key.split("/")[1])
                    ],
                ),
            )
            subprocess.run(
                [
                    blender,
                    "-b",
                    "-t",
                    "2",
                    "--factory-startup",
                    "--python-exit-code",
                    "1",
                    "--python",
                    str(HERE / "rig.py"),
                    "--",
                    str(tmp),
                ],
                check=True,
            )
        dest.rename(out)
    return dict(solids=len(parts), physical_pieces=len(physical), **checks)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("recipe", type=Path)
    p.add_argument("output", type=Path, help="new output directory")
    p.add_argument(
        "--blender", help="Blender executable for an editable joint hierarchy"
    )
    a = p.parse_args()
    print(json.dumps(build(a.recipe, a.output.resolve(), a.blender)))
