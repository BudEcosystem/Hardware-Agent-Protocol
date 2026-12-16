"""Recompute the flange Jacobian along the six archived camera missions from their joint records."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "lib")]
from kit import Layout  # noqa: E402
from kinematics import differential  # noqa: E402


def run(recipe, folder):
    spec = json.loads(recipe.read_bytes())
    installed = (
        folder.parent
        / "six-axis-runtime/hardware/actuator/modular/generated/post-mount/chd-25/pickup/assembly.json"
    )
    if (
        installed.exists()
        and json.loads(installed.read_bytes())["modules"] != spec["modules"]
    ):
        raise ValueError("Recipe does not match the packaged microscope layout")
    layout = Layout(spec["modules"], 0, 0)
    qualification = json.loads((folder / "qualification.json").read_bytes())
    configs = {}
    results = []
    for case in qualification["cases"]:
        path = folder / case["case"] / "mission.json"
        b = path.read_bytes()
        if sha256(b).hexdigest() != case["mission_sha256"]:
            raise ValueError(f"Invalid mission digest for {case['case']}")
        m = json.loads(b)
        counts = Counter()
        turning = []
        worst = None
        park = None
        park_pose = None
        for move, operation in zip(
            m["moves"], m["rounded_harness"]["motions"], strict=True
        ):
            for node in operation["geometry_samples"]:
                q = tuple(node["pose_deg"])
                if q not in configs:
                    r = differential(layout, q)
                    configs[q] = (r["instantaneous_rank"], r["singular_values"][-1])
                rank, sigma = configs[q]
                counts[rank] += 1
                if move["label"] == "turn":
                    turning.append((rank, sigma))
                    if worst is None or sigma < worst["smallest_singular_value"]:
                        worst = dict(
                            station=move["station"],
                            pose_deg=q,
                            smallest_singular_value=sigma,
                        )
            if move["label"] == "park":
                park_pose = move["settled_deg"]
                park = differential(layout, park_pose, verify=True)[
                    "instantaneous_rank"
                ]
        results.append(
            dict(
                case=case["case"],
                mission_sha256=case["mission_sha256"],
                samples=sum(counts.values()),
                samples_by_rank=dict(sorted(counts.items())),
                turn_samples=len(turning),
                turn_min_rank=min(rank for rank, _ in turning),
                turn_minimum=worst,
                park_rank=park,
                park_pose_deg=park_pose,
            )
        )
    return dict(
        kinematic_recipe_sha256=sha256(recipe.read_bytes()).hexdigest(),
        unique_poses=len(configs),
        cases=results,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "captures", type=Path, help="six-axis-runtime-results from the full arm build"
    )
    args = p.parse_args()
    print(
        json.dumps(
            run(HERE / "recipes/six-axis-microscope.json", args.captures), indent=2
        )
    )
