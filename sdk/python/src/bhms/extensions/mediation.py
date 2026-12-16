"""Opt-in Extension ``io.bhms/mediation.v1`` — Passive / Non-BHMS Mediated Devices & Control Maps.

Solves the real-world scenario where a BHMS actuator (such as a 6-DOF robot arm) physically
operates a **non-BHMS** instrument (a manual Zeiss microscope with coarse/fine focus knobs,
objective turret, illumination dimmer, or lab press) OR a coupled BHMS instrument.

Keeps Layer 0 Core 100% free of 3D poses or knob maps:
* A passive target is registered with ``deviceKind: "passive-mediated"``, exposing its
  physical controls (knobs, buttons, levers, turrets, poses in ``arm_base`` frame, tool/grip
  requirements, safety limits, ``operatedVia`` actuator device, and ``verifiedBy`` observer)
  through ``io.bhms/mediation.v1`` and its Agent Manual!
* Automatically attaches ``operates`` / ``operatedBy`` / ``stopCoupledWith`` edges so stopping
  the passive target cascades to the operating arm, and every arm action marks the target
  as ``device.state_perturbed``!
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bhms.protocol.errors import BhmsError
from bhms.runtime.topology import ResourceTopology

MEDIATION_EXT_ID = "io.bhms.mediation.v1"
MEDIATION_EXT_KEY = "io.bhms/mediation.v1"


@dataclass
class MediatedControl:
    """One physical affordance on a passive-mediated device (knob, turret, switch, lever)."""

    control_id: str
    kind: str  # "rotary_knob" | "detent_turret" | "push_button" | "linear_slider" | "toggle_switch"
    description: str
    frame: str  # e.g. "arm_base"
    pose_m: dict[str, float]  # {"x", "y", "z", "qx", "qy", "qz", "qw"} or {"x", "y", "z"}
    required_tool: str = "parallel_gripper"
    grip_force_n: float = 4.0
    limits: dict[str, Any] = field(default_factory=dict)  # e.g. {"minDeg": -180, "maxDeg": 180, "maxTorqueNm": 0.25}
    detents: list[dict[str, Any]] = field(default_factory=list)  # e.g. [{"label": "10x", "angleDeg": 0}, ...]
    verified_by: list[str] = field(default_factory=list)  # e.g. ["overhead-cam/frame", "scope-cam/sharpness"]

    def wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "controlId": self.control_id,
            "kind": self.kind,
            "description": self.description,
            "frame": self.frame,
            "pose": dict(self.pose_m),
            "requiredTool": self.required_tool,
            "gripForceN": self.grip_force_n,
        }
        if self.limits:
            out["limits"] = dict(self.limits)
        if self.detents:
            out["detents"] = list(self.detents)
        if self.verified_by:
            out["verifiedBy"] = list(self.verified_by)
        return out


@dataclass
class PassiveTargetSpec:
    """Complete passive/non-BHMS target operated physically by one or more BHMS actuators."""

    device_id: str
    name: str
    description: str
    operated_by: list[str]
    observed_by: list[str] = field(default_factory=list)
    stop_coupled_with: list[str] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=lambda: ["bhms.mediated.passive"])
    tags: list[str] = field(default_factory=lambda: ["passive-mediated"])
    controls: list[MediatedControl] = field(default_factory=list)
    manual_markdown: str | None = None

    def mediation_wire(self) -> dict[str, Any]:
        return {
            "operatedBy": [{"deviceId": d} for d in self.operated_by],
            "observedBy": [{"deviceId": d} for d in self.observed_by],
            "controls": {c.control_id: c.wire() for c in self.controls},
        }


class MediationExtension:
    """Manages ``passive-mediated`` non-BHMS targets and serves ``io.bhms/mediation.v1``."""

    def __init__(self) -> None:
        self.targets: dict[str, PassiveTargetSpec] = {}

    @property
    def capability(self) -> dict[str, Any]:
        return {"version": 1, "targets": sorted(self.targets)}

    def register_target(self, spec: PassiveTargetSpec, *, server: Any | None = None) -> Any:
        """Register a passive-mediated target and optionally materialize it on a ``DeviceServer``."""
        self.targets[spec.device_id] = spec
        if server is None:
            return None
        coupled = list(dict.fromkeys([*spec.operated_by, *spec.stop_coupled_with]))
        topo = ResourceTopology(
            operated_by={spec.device_id: tuple(spec.operated_by)},
            observed_by={spec.device_id: tuple(spec.observed_by)} if spec.observed_by else {},
            stop_coupled_with={spec.device_id: tuple(coupled)} if coupled else {},
        )
        dev = server.device(
            spec.device_id,
            name=spec.name,
            description=spec.description,
            capabilities=spec.capabilities,
            tags=spec.tags,
            resources=[spec.device_id],
            device_kind="passive-mediated",
            mediation=spec.mediation_wire(),
            topology=topo,
            safety_summary=(
                f"Passive non-BHMS target physically operated by {', '.join(spec.operated_by)}. "
                f"Calling stop on {spec.device_id} cascades immediately to {', '.join(coupled)}."
            ),
        )

        @dev.property(evidence="reported", description="List of physical control IDs operable via the mediating actuator.")
        def control_ids() -> list[str]:
            return [c.control_id for c in spec.controls]

        dev.report_alive()
        if spec.manual_markdown:
            dev.set_manual(spec.manual_markdown, provenance="operator-commissioned")
        else:
            lines = [
                f"# {spec.name} (`{spec.device_id}`) — Passive Mediated Target",
                "",
                "## overview",
                f"{spec.description}",
                f"- **Device Kind:** `passive-mediated` (has NO native electronic control bus; all actuation is mediated physically by `{', '.join(spec.operated_by)}`).",
                f"- **Observed/Verified By:** `{', '.join(spec.observed_by) or 'operator visual inspection'}`.",
                "",
                "## workflows",
                "Use the mediating actuator's actions to engage the physical controls below:",
            ]
            for c in spec.controls:
                pose = ", ".join(f"{k}={v}" for k, v in c.pose_m.items())
                lines.append(
                    f"- **`{c.control_id}`** ({c.kind}): {c.description}. Pose in `{c.frame}`: `{pose}`; "
                    f"tool=`{c.required_tool}`, gripForce={c.grip_force_n} N, limits={c.limits}."
                )
            lines += [
                "",
                "## shutdown_and_stop",
                f"Stopping `{spec.device_id}` automatically cascades `stop` to `{', '.join(coupled)}` so the mediating actuator halts immediately.",
            ]
            dev.set_manual("\n".join(lines), provenance="operator-commissioned")
        return dev

    def attach(self, server: Any) -> None:
        """Register ``io.bhms/mediation.v1`` on a ``DeviceServer`` or ``Gateway``."""

        def _auth(ctx: Any) -> Any:
            return server.auth.authenticate(ctx) if hasattr(server, "auth") else server.authenticate(ctx)

        async def _list(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not p.can_read:
                raise BhmsError("UNAUTHORIZED", "listing mediated targets requires read scope")
            return {
                "targets": [
                    {
                        "deviceId": t.device_id,
                        "name": t.name,
                        "operatedBy": list(t.operated_by),
                        "observedBy": list(t.observed_by),
                        "controlIds": [c.control_id for c in t.controls],
                    }
                    for t in self.targets.values()
                ]
            }

        async def _describe(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not p.can_read:
                raise BhmsError("UNAUTHORIZED", "describing mediated target requires read scope")
            did = params.get("deviceId") if isinstance(params, dict) else None
            # Support both bare and namespaced device IDs
            spec = self.targets.get(did) if isinstance(did, str) else None
            if spec is None and isinstance(did, str) and "/" in did:
                spec = self.targets.get(did.split("/", 1)[1])
            if spec is None:
                raise BhmsError("UNKNOWN_DEVICE", f"no passive-mediated target {did!r}", field="deviceId",
                                bound=sorted(self.targets))
            return {
                "deviceId": did,
                "name": spec.name,
                "deviceKind": "passive-mediated",
                "mediation": spec.mediation_wire(),
            }

        server.extension(
            MEDIATION_EXT_KEY,
            self.capability,
            {
                f"{MEDIATION_EXT_ID}/targets/list": _list,
                f"{MEDIATION_EXT_ID}/targets/describe": _describe,
            },
        )


__all__ = [
    "MEDIATION_EXT_ID",
    "MEDIATION_EXT_KEY",
    "MediatedControl",
    "MediationExtension",
    "PassiveTargetSpec",
]
