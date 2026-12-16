"""Run the same metrology-limit witness at two simulated bearing stiffnesses."""

import argparse
import json
import subprocess
import sys
from urllib.request import urlopen

import numpy as np

from joint_mount_chd_force_direction import DIRECTORY, DEST, digest
from joint_mount_chd_guide_tensor import matrix

MODEL = "qwen2.5vl:3b"


def model_digest():
    with urlopen("http://127.0.0.1:11434/api/tags", timeout=10) as reply:
        models = json.load(reply)["models"]
    return next(x["digest"] for x in models if x["name"] == MODEL)


def parameters():
    path = DIRECTORY / "fit-uncertainty.json"
    data = json.loads(path.read_text())
    worst = max(
        (r for r in data["cases"] if r["bearing_nm_rad"] == 100000),
        key=lambda r: r["peak_guide_radial_n"],
    )
    fits = json.loads((DEST / "synthetic-fits.json").read_text())["soft_tangent"][
        "fits"
    ]
    fit = fits[worst["installation"]]
    name = worst["fit"]
    v = (
        fit["nominal_yz_mm_n"]
        if name == "nominal"
        else fit["vertices_yz_mm_n"][int(name.removeprefix("vertex-"))]
    )
    a = np.deg2rad(worst["rotation_deg"])
    rotate = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    c = rotate @ matrix(v) @ rotate.T
    return [c[0, 0], c[0, 1], c[1, 1]], data["force_n"], worst


def run(k, *, stage_prompt=False, name=None):
    terms, force, witness = parameters()
    root = DEST.parents[1]
    width = json.loads((root / "metrology/synthetic-validation.json").read_text())[
        "13000"
    ]["reversal_width_arcmin"][1]
    name = name or f"force-witness-{k}" + ("-stage" if stage_prompt else "")
    if not name or not all(ch.isalnum() or ch in "-_" for ch in name):
        raise ValueError(
            "use one directory name containing letters, numbers, hyphens or underscores"
        )
    folder = root / "simulation/13000/bearing-gravity" / name
    if folder.exists():
        raise FileExistsError(
            f"{folder} already exists. Choose a fresh --name for this episode."
        )
    identity = model_digest()
    cmd = [
        sys.executable,
        "joint_mount_chd_trial.py",
        "13000",
        "--signed",
        "--home-registration",
        "--reversal-arcmin",
        str(width),
        "--home-flank",
        "1",
        "1",
        "1",
        "1",
        "--takeup-arcmin",
        "2",
        "--paired-feedback",
        "--visual-center",
        "--local-focus",
        "--field",
        "zeiss-lls7",
        "--bearing-gravity",
        str(k),
        "--focus-guide-compliance",
        *map(str, terms),
        "--focus-force",
        *map(str, force),
        "--focus-guide-force-ceiling",
        "20",
        "--provider",
        "ollama",
        "--model",
        MODEL,
        "--refine-visual-spot",
        "--name",
        "bearing-gravity/" + name,
    ]
    if stage_prompt:
        cmd.append("--stage-prompt")
    rc = subprocess.run(cmd).returncode
    result = json.loads((folder / "result.json").read_text())
    assert rc == (0 if result["passed"] else 1)
    assert identity == model_digest() and all(
        t["resolved_models"] == [MODEL] for t in result["trace"]
    )
    (folder / "configuration-witness.json").write_text(
        json.dumps(
            dict(
                local_model_sha256=identity,
                uncertainty_study_sha256=digest(DIRECTORY / "fit-uncertainty.json"),
                source_operation=witness["operation"],
                fit=witness["fit"],
                installation=witness["installation"],
                support_rotation_deg=witness["rotation_deg"],
                command=cmd[1:],
            ),
            indent=2,
        )
        + "\n"
    )
    subprocess.run(
        [sys.executable, "joint_mount_chd_bearing_audit.py", name], check=True
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("bearing", type=int, choices=[100000, 125000])
    p.add_argument(
        "--stage-prompt",
        action="store_true",
        help="use the stage-specific decision prompt",
    )
    p.add_argument("--name", help="Fresh episode directory under bearing-gravity")
    args = p.parse_args()
    run(args.bearing, stage_prompt=args.stage_prompt, name=args.name)
