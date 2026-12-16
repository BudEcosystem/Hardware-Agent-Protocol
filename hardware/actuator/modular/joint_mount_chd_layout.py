"""Digital CHD installation identities for conditional engineering scenarios."""

from functools import cached_property
from hashlib import sha256
import json
from joint_mount_chd_precision import OUT
from kit import Layout, unique_fields


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


class CandidateLayout(Layout):
    inspection_mesh_file = OUT / "arm-mesh.npz"
    service_joint_step = OUT / "joint.step"

    @cached_property
    def mount_properties(self):
        profiles = {
            f"TA90-A/CHD20-simulation-{k}": OUT / "simulation" / str(k) / "profile.json"
            for k in (5000, 13000)
        }
        if (
            self.joint_mount not in profiles
            or self.retainer_model
            or self.joint_inertias
        ):
            raise ValueError("unknown CHD simulation configuration")
        data = json.loads(
            profiles[self.joint_mount].read_bytes(), object_pairs_hook=unique_fields
        )
        if data["revision"] != self.joint_mount or any(
            digest(OUT / k) != v for k, v in data["source_sha256"].items()
        ):
            raise ValueError("CHD simulation CAD or profile differs")
        return data


def installed_mass_scene(xml, layout):
    """Apply an installation's optional mass distribution to the arm or registration scene."""
    from joint_mount_chd_workcell_mount import INSTALLATION

    install = getattr(INSTALLATION.get(), "mass_scene", None)
    return install(xml, layout) if install is not None else xml
