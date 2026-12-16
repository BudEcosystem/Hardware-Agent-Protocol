"""Stage the standalone TA90-A primitive assembly builder from native stock."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED
import cadquery as cq
from seam_service_cad import seated

M = Path(__file__).resolve().parent
G = M / "generated"
P = G / "post-mount"


def stage(dest):
    dest.mkdir(parents=True, exist_ok=False)
    source = M / "primitive_builder"
    for name in (
        "build.py",
        "rig.py",
        "README.md",
        "compare.py",
        "kinematics.py",
        "link_lengths.py",
        "campaign.py",
        "requirements.txt",
        "verify_resize.py",
        "static_load.py",
        "check_static.py",
        "microscope_elastic.py",
        "link_fea.py",
        "bench-load.json",
        "compliance-library.json",
    ):
        shutil.copyfile(source / name, dest / name)
    lib = dest / "lib"
    lib.mkdir()
    for name in (
        "kit.py",
        "rigid_tool.py",
        "chd_primitive_placement.py",
        "chd_face_cad.py",
        "stiffness.py",
    ):
        shutil.copyfile(M / name, lib / name)
    stock = dest / "stock"
    stock.mkdir()
    small = json.loads((P / "chd-20/simulation/13000/profile.json").read_bytes())
    large = json.loads((P / "chd-25/joint-fit.json").read_bytes())
    profiles = {
        "CHD-20-100": small["fixed"] | small["moving"],
        "CHD-25-100": large["inertia"],
    }
    reference = {
        model: {part: {"mass_kg": body["mass_kg"]} for part, body in entries.items()}
        for model, entries in profiles.items()
    }
    reference["rotating_parts"] = sorted(small["moving"])
    (stock / "joint-reference-masses.json").write_text(json.dumps(reference, indent=2) + "\n")
    for model, folder in (("CHD-20-100", P / "chd-20"), ("CHD-25-100", P / "chd-25")):
        shutil.copyfile(folder / "joint.step", stock / (model + ".step"))
        shutil.copyfile(folder / "bom.csv", stock / (model + ".csv"))
    for name in ("elbow", "link"):
        shutil.copyfile(G / (name + ".step"), stock / (name + ".step"))
    seam = cq.Assembly(name="Keyed seam fasteners")
    for name, s in zip(
        ("screw", "washer"),
        sorted(seated().Solids(), key=lambda s: s.Volume(), reverse=True),
        strict=True,
    ):
        seam.add(s, name=name)
    seam.export(str(stock / "seam.step"))
    six = P / "chd-25"

    def read(path):
        return json.loads(path.read_bytes())

    cases = [
        (
            "four-axis",
            P / "layout.json",
            "CHD-20-100",
            read(P / "chd-20/arm-readback.json")["pose_deg"],
        ),
        (
            "six-axis",
            six / "six-axis.json",
            "CHD-25-100",
            read(six / "cad-readback.json")["pose_deg"],
        ),
        (
            "six-axis-reclocked",
            six / "selected-clocks.json",
            "CHD-25-100",
            read(six / "reclocked/cad-readback.json")["pose_deg"],
        ),
        (
            "six-axis-microscope",
            six / "pickup/assembly.json",
            "CHD-25-100",
            read(six / "power-dress/can-grip-trial/motion-selected/focus-fit.json")[
                "pose_deg"
            ],
        ),
    ]
    recipes = dest / "recipes"
    recipes.mkdir()
    mixed = dict(
        revision="TA90-A",
        modules=[
            ["joint", 0],
            ["elbow", 1],
            ["joint", 0],
            ["link", 2],
            ["elbow", 3],
            ["joint", 1],
        ],
        joint_models=["CHD-25-100", "CHD-25-100", "CHD-20-100"],
        pose_deg=[15, -20, 25],
    )
    (recipes / "mixed-three-axis.json").write_text(json.dumps(mixed, indent=2) + "\n")
    (recipes / "mixed-three-axis-180mm.json").write_text(
        json.dumps(dict(**mixed, link_lengths_mm=[180]), indent=2) + "\n"
    )
    for name, file, model, q in cases:
        layout = read(file)
        recipe = dict(
            revision=layout["revision"],
            modules=layout["modules"],
            joint_models=[model] * len(q),
            pose_deg=q,
        )
        (recipes / (name + ".json")).write_text(json.dumps(recipe, indent=2) + "\n")


def archive(path, verified_source=None):
    reviews = P / "primitive-builder-review"
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as temp:
        root = Path(temp) / "primitive-builder"
        stage(root)
        if verified_source is not None:
            for source in root.rglob("*"):
                if not source.is_file():
                    continue
                tested = verified_source / source.relative_to(root)
                if source.name == "seam.step":
                    # The OpenCascade writer puts the export time in the STEP header.
                    def payload(p):
                        return p.read_bytes().split(b"DATA;", 1)[1]

                    if payload(source) != payload(tested):
                        raise ValueError("Seam stock changed after qualification")
                    shutil.copyfile(tested, source)
                elif source.read_bytes() != tested.read_bytes():
                    raise ValueError(
                        f"Source changed after qualification: {source.name}"
                    )
        shutil.copyfile(
            G / "interface-inspection.pdf", root / "interface-inspection.pdf"
        )
        shutil.copyfile(
            reviews / "primitive-arrangements.pdf", root / "primitive-arrangements.pdf"
        )
        shutil.copytree(reviews / "verification", root / "verification")
        shutil.copytree(reviews / "static-load", root / "static-load")
        shutil.copytree(
            reviews / "mixed-three-axis-180mm", root / "mixed-three-axis-180mm"
        )
        files = sorted(p for p in root.rglob("*") if p.is_file())
        hashes = {
            p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in files
        }
        (root / "SHA256SUMS.txt").write_text(
            "".join(f"{v}  {k}\n" for k, v in hashes.items())
        )
        out = Path(temp) / "bundle.zip"
        with ZipFile(out, "w", ZIP_DEFLATED) as z:
            for f in [*files, root / "SHA256SUMS.txt"]:
                z.write(f, Path("primitive-builder") / f.relative_to(root))
        with ZipFile(out) as z:
            for k, v in hashes.items():
                if sha256(z.read("primitive-builder/" + k)).hexdigest() != v:
                    raise ValueError(k)
        out.replace(path)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("destination", type=Path)
    p.add_argument("--archive", action="store_true")
    p.add_argument(
        "--verified-source",
        type=Path,
        help="compare with the exact directory used in qualification",
    )
    args = p.parse_args()
    if args.archive:
        archive(args.destination, args.verified_source)
    else:
        stage(args.destination)
