"""TriAct arm module frames. Dimensions in mm, rotations right handed."""

from copy import copy
from dataclasses import asdict, dataclass
from functools import cached_property
from pathlib import Path
from types import MappingProxyType
import hashlib
import json
import math
import numbers

import numpy as np

from rigid_tool import RigidTool

ROOT = Path(__file__).resolve().parent
REVISION = "TA90-A"
POST_MOUNT = "TA90-A/post-mount-1"
JOINT_MM, LINK_MM, ELBOW_MM = 160, 130, 76
# Common interface, measured from each mating face.
FACE_R, BOLT_R, PILOT_R, THROAT_R = 48, 40, 24, 9
FACE_T, PILOT_H, KEY_R = 10, 2, 34
# FHA-17C-100-L, C1024, brake option. See README for table references.
CONTINUOUS_NM, HOLDING_NM, REFLECTED_KGM2 = 28.0, 49.0, 1.09
CLOSE_S = 0.100
LIMIT_DEG = 65  # restricted study range for external cable loops


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate assembly field {key!r}")
        result[key] = value
    return result


def encode_profile(value):
    if isinstance(value, MappingProxyType):
        return dict(value)
    raise TypeError(f"unsupported assembly value of type {type(value).__name__}")


def freeze_profile(value):
    """Take a recursively detached, read-only snapshot of resolved profile data."""
    if isinstance(value, (dict, MappingProxyType)):
        return MappingProxyType({k: freeze_profile(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze_profile(v) for v in value)
    return value


def transform(x=0.0, y=0.0, z=0.0, *, pitch=0.0, roll_z=0.0):
    p, r = map(math.radians, (pitch, roll_z))
    cp, sp, cr, sr = math.cos(p), math.sin(p), math.cos(r), math.sin(r)
    return np.array(
        [[cr * cp, -sr, cr * sp, x], [sr * cp, cr, sr * sp, y], [-sp, 0.0, cp, z], [0.0, 0.0, 0.0, 1.0]]
    )


EXITS = {
    "joint": transform(z=JOINT_MM),
    "link": transform(z=LINK_MM),
    "elbow": transform(x=ELBOW_MM, z=ELBOW_MM, pitch=90),
}


@dataclass(frozen=True)
class JointInertia:
    serial: str
    estimate_kgm2: float
    lower_kgm2: float
    upper_kgm2: float
    receipt_sha256: str

    def __post_init__(self):
        if not isinstance(self.serial, str) or not self.serial.strip():
            raise ValueError("joint inertia needs a specimen serial")
        if (
            not isinstance(self.receipt_sha256, str)
            or len(self.receipt_sha256) != 64
            or any(c not in "0123456789abcdef" for c in self.receipt_sha256)
        ):
            raise ValueError("joint inertia needs a lowercase SHA-256 receipt identity")
        values = (self.lower_kgm2, self.estimate_kgm2, self.upper_kgm2)
        if (
            any(type(v) not in (int, float) or not math.isfinite(v) for v in values)
            or not 0 < values[0] <= values[1] <= values[2]
        ):
            raise ValueError("invalid joint inertia estimate or interval")


@dataclass(frozen=True)
class Layout:
    modules: tuple
    payload_kg: float  # combined terminal fitting and workpiece
    payload_offset_mm: float

    # A guided installation binds both its machined elbows and cable limits to the assembly ID.
    guided_camera_deg_per_m: int | None = None

    tool_model: str | None = None
    motor_harness: str | None = None
    joint_inertias: tuple[JointInertia,...] | None = None

    retainer_model: str | None = None
    rigid_tool: RigidTool | None = None
    joint_mount: str | None = None

    @cached_property
    def mount_properties(self):
        if self.joint_mount is None:
            return None
        if self.joint_mount != POST_MOUNT or self.retainer_model:
            raise ValueError("unknown joint mount or incompatible retainer")
        data = json.loads(
            (ROOT / "generated/post-mount/inertias.json").read_text(),
            object_pairs_hook=unique_fields,
        )
        if data["revision"] != self.joint_mount:
            raise ValueError("joint mount mass profile revision differs")
        return data

    @cached_property
    def retainer(self):
        if self.retainer_model is None:
            return None
        if (self.retainer_model != "J5-Cobot100-A" or self.motor_harness != "motor-rack-F-coupon-sim"
                or self.tool_model != "ace-cmount-split-yoke-A" or self.harness["clocks"][4] != 0):
            raise ValueError("rear brake study requires its registered fifth joint and carrier clock")
        data = json.loads((ROOT / "workcell/inspection_carrier/retainer/cad/properties.json").read_text(), object_pairs_hook=unique_fields)
        return {k:data[k] for k in ("fixed_delta","output_delta","carrier_delta")}

    @cached_property
    def harness(self):
        if self.motor_harness is None:
            return None
        profiles = {
            "motor-rack-A": "installation.json",
            "motor-rack-B": "rack-b/installation.json",
            "motor-rack-C": "rack-c/installation.json",
            "motor-rack-D": "rack-d/installation.json",
            "motor-rack-E": "rack-e/installation.json",
            "motor-rack-F": "rack-f/installation.json",
            "motor-rack-F-coupon-sim": "coupon-bench/installation.json",
        }
        if self.motor_harness not in profiles or not self.head:
            raise ValueError("motor harness requires the registered camera installation")
        path = ROOT / "generated/motor-harness" / profiles[self.motor_harness]
        config = json.loads(path.read_text(), object_pairs_hook=unique_fields)
        if config["revision"] != self.motor_harness:
            raise ValueError("motor harness revision differs from the registered installation")
        prefix = tuple(map(tuple, config["registered_module_prefix"]))
        if self.modules[:len(prefix)] != prefix or any(
            kind != "link" for kind, _ in self.modules[len(prefix):]
        ):
            raise ValueError("stator arrangement differs from the registered rack")
        return config

    @cached_property
    def head(self):
        if self.tool_model is None:
            return None
        profiles = {
            "ace-cmount-A": "generated/camera-head/head.json",
            "ace-cmount-split-yoke-A": "workcell/inspection_carrier/yoke/cad/installed-head.json",
        }
        if self.tool_model not in profiles or self.guided_camera_deg_per_m is None:
            raise ValueError(
                "the Ace camera head requires a guided camera installation"
            )
        return json.loads((ROOT / profiles[self.tool_model]).read_text(), object_pairs_hook=unique_fields)

    @property
    def load_offset_mm(self):
        return self.head["c_front_z_mm"] if self.head else self.payload_offset_mm

    @property
    def work_point_mm(self):
        if self.rigid_tool:
            rotation = transform(roll_z=90*self.rigid_tool.clock_quarters)[:3,:3]
            return tuple(rotation @ self.rigid_tool.work_point_mm)
        return (0.0, 0.0, self.load_offset_mm)

    def __post_init__(self):
        if not isinstance(self.modules, (list, tuple)) or not 1 <= len(self.modules) <= 24:
            raise ValueError("supply 1 to 24 ordered modules")
        rows = []
        for row in self.modules:
            if (not isinstance(row, (list, tuple)) or len(row) != 2
                    or not isinstance(row[0], str) or row[0] not in EXITS
                    or isinstance(row[1], bool) or not isinstance(row[1], numbers.Integral)
                    or row[1] not in range(4)):
                raise ValueError("each entry requires a module and a quarter-turn index 0..3")
            rows.append((row[0], int(row[1])))
        object.__setattr__(self, "modules", tuple(rows))
        if not 1 <= self.axes <= 6:
            raise ValueError("assembly supports one to six powered axes")
        for key in ("payload_kg", "payload_offset_mm"):
            value = getattr(self, key)
            if isinstance(value, bool) or not isinstance(value, numbers.Real):
                raise ValueError(f"{key} must be a finite number")
            try:
                value = float(value)
            except OverflowError as exc:
                raise ValueError(f"{key} must be a finite number") from exc
            if not math.isfinite(value):
                raise ValueError(f"{key} must be a finite number")
            if value < 0 and not (self.rigid_tool is not None and key == "payload_offset_mm"):
                raise ValueError(f"{key} must be a finite nonnegative number")
            # Match the numeric representation used by file-backed TA90-A identities.
            object.__setattr__(self, key, value)
        if self.rigid_tool is not None:
            if not isinstance(self.rigid_tool, RigidTool) or self.tool_model or self.guided_camera_deg_per_m is not None:
                raise ValueError("a rigid tool requires its own terminal installation")
            if not math.isfinite(self.payload_kg) or self.payload_kg <= 0 or self.payload_offset_mm != self.rigid_tool.center_mm[2]:
                raise ValueError("payload must match the rigid tool mass and axial center")
        if self.joint_inertias is not None:
            if not isinstance(self.joint_inertias, (list, tuple)) or len(self.joint_inertias) != self.axes or any(
                not isinstance(j, JointInertia) for j in self.joint_inertias
            ):
                raise ValueError(
                    "match one inertia receipt to each powered axis in assembly order"
                )
            object.__setattr__(self, "joint_inertias", tuple(self.joint_inertias))
            if (
                len({j.serial for j in self.joint_inertias}) != self.axes
                or len({j.receipt_sha256 for j in self.joint_inertias}) != self.axes
            ):
                raise ValueError(
                    "inertia specimen serials and receipts must be distinct"
                )
        if self.joint_mount is not None:
            _ = self.mount_properties
        if self.motor_harness is not None:
            _ = self.harness
        if self.retainer_model is not None:
            _ = self.retainer
        if self.head:
            props = self.head["properties"]
            if (not math.isclose(self.payload_kg, props["mass_kg"], rel_tol=0, abs_tol=1e-8)
                    or not math.isclose(self.payload_offset_mm, 1000 * props["center_m"][2], rel_tol=0, abs_tol=1e-6)):
                raise ValueError("payload fields must match the installed camera head CAD")

        rating = self.guided_camera_deg_per_m
        if rating is not None and (
            type(rating) is not int or rating not in (180, 270, 360)
            or all(kind != "elbow" for kind, _ in self.modules)
        ):
            raise ValueError("guided camera installation requires elbows and 180, 270 or 360 deg/m")

    @classmethod
    def read(cls, path):
        spec = json.loads(Path(path).read_text(), object_pairs_hook=unique_fields)
        if not isinstance(spec, dict):
            raise ValueError("assembly manifest must be a JSON object")
        tool = RigidTool.parse(spec["rigid_tool"]) if "rigid_tool" in spec else None
        if tool:
            if "payload_offset_mm" in spec:
                raise ValueError("rigid tool declares the complete payload center")
            spec = {**spec, "payload_offset_mm": tool.center_mm[2]}
        if (
            (set(spec) - {"guided_camera_deg_per_m", "tool_model", "motor_harness", "joint_inertias", "retainer_model", "rigid_tool", "joint_mount"}) != {"revision", "modules", "payload_kg", "payload_offset_mm"}
            or spec["revision"] != REVISION
        ):
            raise ValueError("unknown assembly fields or interface revision")
        if (
            "guided_camera_deg_per_m" in spec
            and spec["guided_camera_deg_per_m"] is None
        ):
            raise ValueError("specify a numeric guided cable rating")
        if "tool_model" in spec and not isinstance(spec["tool_model"], str):
            raise ValueError("tool_model requires a named tool")
        if "motor_harness" in spec and not isinstance(spec["motor_harness"], str):
            raise ValueError("motor_harness requires a named installation")
        if "retainer_model" in spec and not isinstance(spec["retainer_model"], str):
            raise ValueError("retainer_model requires a named installation")
        if "joint_mount" in spec and not isinstance(spec["joint_mount"], str):
            raise ValueError("joint_mount requires a named mount")
        inertias = None
        if "joint_inertias" in spec:
            rows = spec["joint_inertias"]
            if not isinstance(rows, list) or any(
                not isinstance(r, dict)
                or set(r) != set(JointInertia.__dataclass_fields__)
                for r in rows
            ):
                raise ValueError("invalid joint inertia receipt fields")
            inertias = tuple(JointInertia(**r) for r in rows)
        return cls(
            spec["modules"],
            spec["payload_kg"],
            spec["payload_offset_mm"],
            spec.get("guided_camera_deg_per_m"),
            spec.get("tool_model"),
            spec.get("motor_harness"),
            inertias,
            spec.get("retainer_model"),
            tool,
            spec.get("joint_mount"),
        )

    def compiled_snapshot(self):
        installed = copy(self)
        for name in ("head", "harness", "retainer", "mount_properties"):
            object.__setattr__(installed, name, freeze_profile(getattr(self, name)))
        return installed

    def to_spec(self):
        spec = {"revision": REVISION, "modules": [list(m) for m in self.modules], "payload_kg": self.payload_kg}
        if self.rigid_tool is None:
            spec["payload_offset_mm"] = self.payload_offset_mm
        else:
            spec["rigid_tool"] = asdict(self.rigid_tool)
        for key in ("guided_camera_deg_per_m", "tool_model", "motor_harness", "retainer_model", "joint_mount"):
            if getattr(self,key) is not None:
                spec[key] = getattr(self,key)
        if self.joint_inertias is not None:
            spec["joint_inertias"] = [asdict(j) for j in self.joint_inertias]
        return spec

    @property
    def axes(self):
        return sum(part == "joint" for part, _ in self.modules)

    @property
    def identity(self):
        fields = [REVISION, self.modules, self.payload_kg, self.payload_offset_mm]
        if self.guided_camera_deg_per_m is not None:
            fields.extend(["R45-guide-A", self.guided_camera_deg_per_m])
        if self.head:
            fields.extend([self.tool_model, self.head["properties"], self.head["bounds_mm"], self.head["sensor_z_mm"], self.load_offset_mm])
        if self.harness:
            fields.append(self.harness)
        if self.mount_properties:
            fields.extend([self.joint_mount, self.mount_properties])
        if self.joint_inertias is not None:
            fields.append(["joint-inertias", [asdict(j) for j in self.joint_inertias]])
        if self.rigid_tool:
            fields.extend(["rigid-tool-v1", asdict(self.rigid_tool)])
        if self.retainer:
            fields.extend([self.retainer_model, self.retainer])
        return hashlib.sha256(json.dumps(fields, separators=(",", ":"), default=encode_profile).encode()).hexdigest()

    def frames(self, degrees):
        """Return input frames in chain order and the final mating face."""
        if len(degrees) != self.axes or any(
            isinstance(a, bool)
            or not isinstance(a, numbers.Real)
            or not math.isfinite(a)
            or abs(a) > LIMIT_DEG
            for a in degrees
        ):
            raise ValueError(f"supply {self.axes} finite joint angles in ±{LIMIT_DEG} degrees")
        tcp = np.eye(4)
        inputs = []
        angles = iter(degrees)
        for part, quarter in self.modules:
            frame = tcp @ transform(roll_z=90 * quarter)
            inputs.append(frame)
            tcp = frame @ EXITS[part]
            if part == "joint":
                tcp = tcp @ transform(roll_z=next(angles))
        return inputs, tcp
