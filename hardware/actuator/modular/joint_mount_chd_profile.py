"""Build scenario mass properties from the CHD bench CAD with explicit motor hypotheses."""

from hashlib import sha256
import json

import cadquery as cq
import numpy as np
from joint_mount_chd_adapter import OUT, build
from kit import Layout


def write_profiles():
    parts = build()
    # The published motor mass includes both sides. Split it between the exterior
    # housing and output envelopes for the engineering scenario only.
    props = {"fixed": {}, "moving": {}}
    for n, (solid, density) in parts.items():
        moving = n.startswith(("CHD-rotor", "rotor-")) or n == "joint-key"
        if n.startswith("CHD-"):
            density = (0.10 if moving else 1.00) / (solid.Volume() * 1e-9)
        props["moving" if moving else "fixed"][n] = dict(
            mass_kg=round(solid.Volume() * density * 1e-9, 12),
            center_m=np.round(np.array(solid.Center().toTuple()) * 0.001, 11).tolist(),
            inertia_kgm2=np.round(
                np.array(cq.Shape.matrixOfInertia(solid)) * density * 1e-15, 13
            ).tolist(),
        )
    ref = Layout.read(OUT.parent / "layout.json")
    mass = sum(v["mass_kg"] for side in props.values() for v in side.values())
    assert (
        abs(
            mass
            - json.loads((OUT / "geometry.json").read_bytes())[
                "bare_joint_mass_estimate_kg"
            ]
        )
        < 1e-8
    )
    # Both scenarios have exactly the same rigid components.
    for gear in (5000, 13000):
        folder = OUT / "simulation" / str(gear)
        folder.mkdir(parents=True, exist_ok=True)
        name = f"TA90-A/CHD20-simulation-{gear}"
        spec = ref.to_spec()
        spec["joint_mount"] = name
        (folder / "layout.json").write_text(json.dumps(spec, indent=2) + "\n")
        profile = dict(
            revision=name,
            **props,
            remaining_joint_allowance_kg=ref.mount_properties[
                "remaining_joint_allowance_kg"
            ],
            simulated_motor=dict(
                gear_nm_rad=gear,
                bearing_nm_rad=100000,
                bearing_z_mm=88.05,
                armature_kgm2=0.20,
                housing_kg=1.0,
                rotor_kg=0.10,
                drive_effort_cap_nm=28.0,
                test_tilt_limit_nm=100.0,
                test_static_force_limit_n=1000.0,
            ),
            source_sha256={
                n: sha256((OUT / n).read_bytes()).hexdigest()
                for n in (
                    "arm.step",
                    "joint.step",
                    "rotor-adapter-fea.json",
                    "stator-carrier-fea.json",
                )
            },
        )
        (folder / "profile.json").write_text(json.dumps(profile, indent=2) + "\n")


if __name__ == "__main__":
    write_profiles()
