"""Mass properties of the fitted size-25 joint for static and inverse-dynamics tests."""

from functools import cached_property
from hashlib import sha256
import json

from kit import Layout, ROOT

OUT = ROOT / "generated/post-mount/chd-25"
REVISION = "TA90-A/CHD25-fitted-engineering"


class Fitted25(Layout):
    @cached_property
    def mount_properties(self):
        if self.joint_mount != REVISION or self.retainer_model or self.joint_inertias:
            raise ValueError("unsupported size-25 engineering installation")
        fit = json.loads((OUT / "joint-fit.json").read_bytes())
        if sha256((OUT / "joint.step").read_bytes()).hexdigest() != fit["step_sha256"]:
            raise ValueError("CHD-25 mass model differs from released STEP")
        bodies = {"fixed": {}, "moving": {}}
        hardware = 0.0
        for k, v in sorted(fit["inertia"].items()):
            side = (
                "moving"
                if k.startswith(("rotor-", "CHD-rotor")) or k == "joint-key"
                else "fixed"
            )
            bodies[side][k] = v
            if "screw-" in k or "washer-" in k:
                hardware += v["mass_kg"]
        return dict(
            revision=REVISION,
            **bodies,
            remaining_joint_allowance_kg=0.35 - hardware,
            source_sha256=fit["step_sha256"],
        )
