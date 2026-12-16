"""Opt-in Extension ``io.bhms/frames.v1`` — 3D Rigid Spatial Coordinate Frame Transform Graph.

Keeps Layer 0 Core 100% free of kinematics or 3D matrices while giving multi-instrument physical AI
systems (arms, gantry stages, microscopes, overhead cameras) an explicit, verifiable transform graph:

* Every edge stores a 3D rigid transform ``(t=[x,y,z] in m, q=[qx,qy,qz,qw])`` from ``parent`` → ``child``,
  along with a canonical ``calibrationDigest`` and an optional ``validUntil`` deadline (expired
  calibrations fail loudly with ``STALE``!).
* ``io.bhms.frames.v1/transform`` performs BFS composition across arbitrary frame chains
  (including automatic inversion of reverse edges) and explicit UCUM length unit conversion
  (``m``, ``cm``, ``mm``, ``um``).
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from bhms.protocol.canonical import digest
from bhms.protocol.errors import BhmsError
from bhms.runtime.operations import iso, now_ns

FRAMES_EXT_ID = "io.bhms.frames.v1"
FRAMES_EXT_KEY = "io.bhms/frames.v1"

_TO_METERS: dict[str, float] = {
    "m": 1.0,
    "cm": 1e-2,
    "mm": 1e-3,
    "um": 1e-6,
}


def _quat_norm(q: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    n = math.sqrt(q[0] ** 2 + q[1] ** 2 + q[2] ** 2 + q[3] ** 2)
    if n < 1e-12:
        return (0.0, 0.0, 0.0, 1.0)
    return (q[0] / n, q[1] / n, q[2] / n, q[3] / n)


def _quat_mul(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return _quat_norm((
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    ))


def _quat_inv(q: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    qx, qy, qz, qw = _quat_norm(q)
    return (-qx, -qy, -qz, qw)


def _quat_rotate(q: tuple[float, float, float, float], v: tuple[float, float, float]) -> tuple[float, float, float]:
    """Rotate 3D vector ``v`` by unit quaternion ``q = (qx, qy, qz, qw)``."""
    qx, qy, qz, qw = _quat_norm(q)
    vx, vy, vz = v
    tx = 2.0 * (qy * vz - qz * vy)
    ty = 2.0 * (qz * vx - qx * vz)
    tz = 2.0 * (qx * vy - qy * vx)
    return (
        vx + qw * tx + (qy * tz - qz * ty),
        vy + qw * ty + (qz * tx - qx * tz),
        vz + qw * tz + (qx * ty - qy * tx),
    )


def _compose(
    t1: tuple[float, float, float], q1: tuple[float, float, float, float],
    t2: tuple[float, float, float], q2: tuple[float, float, float, float],
) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
    """Compose ``T1 * T2`` (apply T2 then T1): ``p_out = t1 + R(q1) * (t2 + R(q2) * p)``."""
    rt2 = _quat_rotate(q1, t2)
    return (t1[0] + rt2[0], t1[1] + rt2[1], t1[2] + rt2[2]), _quat_mul(q1, q2)


def _invert(
    t: tuple[float, float, float], q: tuple[float, float, float, float],
) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
    qi = _quat_inv(q)
    rt = _quat_rotate(qi, (-t[0], -t[1], -t[2]))
    return rt, qi


@dataclass
class FrameEdge:
    """Rigid transform mapping coordinates in ``child`` frame into ``parent`` frame (``p_parent = t + R(q) * p_child``)."""

    parent: str
    child: str
    translation_m: tuple[float, float, float]
    quaternion: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
    valid_until_mono: float | None = None
    valid_until_iso: str | None = None
    calibration_digest: str = ""

    def __post_init__(self) -> None:
        self.quaternion = _quat_norm(self.quaternion)
        if not self.calibration_digest:
            self.calibration_digest = digest({
                "parent": self.parent,
                "child": self.child,
                "t": [round(x, 9) for x in self.translation_m],
                "q": [round(x, 9) for x in self.quaternion],
            })

    def is_stale(self) -> bool:
        return self.valid_until_mono is not None and time.monotonic() >= self.valid_until_mono

    def wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "parent": self.parent,
            "child": self.child,
            "translationM": list(self.translation_m),
            "quaternion": list(self.quaternion),
            "calibrationDigest": self.calibration_digest,
            "stale": self.is_stale(),
        }
        if self.valid_until_iso is not None:
            out["validUntil"] = self.valid_until_iso
        return out


class FramesExtension:
    """Implements ``io.bhms/frames.v1`` spatial coordinate transform graph (3D points, vectors, 6-DOF poses, dynamic edges)."""

    def __init__(self) -> None:
        self._edges: dict[tuple[str, str], FrameEdge] = {}
        self._dynamic: dict[tuple[str, str], Callable[[], tuple[tuple[float, float, float], tuple[float, float, float, float]]]] = {}

    def _all_edges(self) -> list[FrameEdge]:
        edges = dict(self._edges)
        for (parent, child), provider in self._dynamic.items():
            t_m, q = provider()
            edges[(parent, child)] = FrameEdge(
                parent, child,
                (float(t_m[0]), float(t_m[1]), float(t_m[2])),
                (float(q[0]), float(q[1]), float(q[2]), float(q[3])),
            )
        return list(edges.values())

    @property
    def capability(self) -> dict[str, Any]:
        pairs = set(self._edges) | set(self._dynamic)
        frames = sorted({f for pair in pairs for f in pair})
        return {"version": 1, "frames": frames, "pose": True, "dynamic": bool(self._dynamic)}

    def set_dynamic_transform(
        self,
        parent: str,
        child: str,
        provider: Callable[[], tuple[tuple[float, float, float], tuple[float, float, float, float]]],
    ) -> None:
        """Register a live dynamic transform ``parent -> child`` (e.g., moving drone body, robot wrist, gimbal)."""
        self._dynamic[(parent, child)] = provider

    def set_transform(
        self,
        parent: str,
        child: str,
        translation: tuple[float, float, float] | list[float],
        quaternion: tuple[float, float, float, float] | list[float] = (0.0, 0.0, 0.0, 1.0),
        *,
        unit: str = "m",
        ttl_s: float | None = None,
    ) -> FrameEdge:
        if unit not in _TO_METERS:
            raise BhmsError("UNIT_MISMATCH", f"unsupported length unit {unit!r}", field="unit",
                            bound=list(_TO_METERS))
        if not isinstance(translation, (list, tuple)) or len(translation) != 3:
            raise BhmsError("INVALID_ARGUMENT", "translation must be a 3-element [x, y, z] vector", field="translation")
        if not isinstance(quaternion, (list, tuple)) or len(quaternion) != 4:
            raise BhmsError("INVALID_ARGUMENT", "quaternion must be a 4-element [qx, qy, qz, qw] vector", field="quaternion")
        scale = _TO_METERS[unit]
        t_m = (float(translation[0]) * scale, float(translation[1]) * scale, float(translation[2]) * scale)
        q = (float(quaternion[0]), float(quaternion[1]), float(quaternion[2]), float(quaternion[3]))
        if not all(math.isfinite(v) for v in (*t_m, *q)):
            raise BhmsError("INVALID_ARGUMENT", "translation and quaternion must contain finite numbers")
        if ttl_s is not None and not math.isfinite(ttl_s):
            raise BhmsError("INVALID_ARGUMENT", "ttlS must be a finite number", field="ttlS")
        valid_mono = (time.monotonic() + ttl_s) if ttl_s is not None else None
        valid_iso = iso(now_ns() + int(ttl_s * 1_000_000_000)) if ttl_s is not None else None
        edge = FrameEdge(parent, child, t_m, q, valid_until_mono=valid_mono, valid_until_iso=valid_iso)
        self._edges[(parent, child)] = edge
        return edge

    def resolve_transform(self, source_frame: str, target_frame: str) -> tuple[tuple[float, float, float], tuple[float, float, float, float], str]:
        """Find transform mapping coordinates in ``source_frame`` into ``target_frame`` (``p_target = t + R(q) * p_source``).

        Prefers a fresh path if multiple paths exist; raises ``STALE`` only if all connecting paths include an expired edge.
        """
        if source_frame == target_frame:
            return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), digest({"identity": source_frame})
        adj: dict[str, list[tuple[str, tuple[float, float, float], tuple[float, float, float, float], FrameEdge]]] = {}
        for edge in self._all_edges():
            adj.setdefault(edge.child, []).append((edge.parent, edge.translation_m, edge.quaternion, edge))
            inv_t, inv_q = _invert(edge.translation_m, edge.quaternion)
            adj.setdefault(edge.parent, []).append((edge.child, inv_t, inv_q, edge))

        if source_frame not in adj or target_frame not in adj:
            raise BhmsError("FRAME_MISMATCH", f"unknown frame in transform {source_frame!r} -> {target_frame!r}",
                            bound=sorted(adj), hint="inspect available frames with io.bhms.frames.v1/frames/list")

        def _bfs(allow_stale: bool) -> tuple[tuple[float, float, float], tuple[float, float, float, float], list[FrameEdge]] | None:
            q_bfs: deque[tuple[str, tuple[float, float, float], tuple[float, float, float, float], list[FrameEdge]]] = deque([
                (source_frame, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), []),
            ])
            visited = {source_frame}
            while q_bfs:
                cur, cur_t, cur_q, used = q_bfs.popleft()
                if cur == target_frame:
                    return cur_t, cur_q, used
                for nxt, step_t, step_q, edge in adj.get(cur, ()):
                    if nxt in visited:
                        continue
                    if not allow_stale and edge.is_stale():
                        continue
                    visited.add(nxt)
                    nt, nq = _compose(step_t, step_q, cur_t, cur_q)
                    q_bfs.append((nxt, nt, nq, [*used, edge]))
            return None

        fresh_res = _bfs(allow_stale=False)
        if fresh_res is not None:
            cur_t, cur_q, used = fresh_res
            return cur_t, cur_q, digest({"chain": [e.calibration_digest for e in used]})

        stale_res = _bfs(allow_stale=True)
        if stale_res is not None:
            for edge in stale_res[2]:
                if edge.is_stale():
                    raise BhmsError(
                        "STALE",
                        f"spatial calibration edge {edge.parent}->{edge.child} expired at {edge.valid_until_iso}",
                        field="calibrationDigest",
                        hint="re-calibrate the spatial transform via io.bhms.frames.v1/frames/set before transforming",
                    )
        raise BhmsError("FRAME_MISMATCH", f"no transform path from {source_frame!r} to {target_frame!r}",
                        hint="frames are in disconnected components; register a linking edge via frames/set")

    @staticmethod
    def _parse_xyz(raw: Any, field_name: str) -> tuple[float, float, float]:
        try:
            if isinstance(raw, dict):
                xyz = (float(raw["x"]), float(raw["y"]), float(raw["z"]))
            elif isinstance(raw, (list, tuple)) and len(raw) == 3:
                xyz = (float(raw[0]), float(raw[1]), float(raw[2]))
            else:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise BhmsError("INVALID_ARGUMENT", f"{field_name} must be {{x, y, z}} or [x, y, z]", field=field_name) from None
        if not all(math.isfinite(v) for v in xyz):
            raise BhmsError("INVALID_ARGUMENT", f"{field_name} coordinates must be finite", field=field_name)
        return xyz

    @staticmethod
    def _parse_quat(raw: Any, field_name: str = "orientation") -> tuple[float, float, float, float]:
        try:
            if isinstance(raw, dict):
                q = (float(raw["x"]), float(raw["y"]), float(raw["z"]), float(raw["w"]))
            elif isinstance(raw, (list, tuple)) and len(raw) == 4:
                q = (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
            else:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise BhmsError("INVALID_ARGUMENT", f"{field_name} must be {{x, y, z, w}} or [qx, qy, qz, qw]", field=field_name) from None
        if not all(math.isfinite(v) for v in q):
            raise BhmsError("INVALID_ARGUMENT", f"{field_name} components must be finite", field=field_name)
        return _quat_norm(q)

    def transform_point(
        self,
        point: dict[str, float] | list[float],
        source_frame: str,
        target_frame: str,
        *,
        unit: str = "m",
        target_unit: str | None = None,
    ) -> dict[str, Any]:
        if unit not in _TO_METERS:
            raise BhmsError("UNIT_MISMATCH", f"unsupported unit {unit!r}", field="unit", bound=list(_TO_METERS))
        out_unit = target_unit or unit
        if out_unit not in _TO_METERS:
            raise BhmsError("UNIT_MISMATCH", f"unsupported targetUnit {out_unit!r}", field="targetUnit", bound=list(_TO_METERS))
        px, py, pz = self._parse_xyz(point, "point")
        s_in = _TO_METERS[unit]
        p_m = (px * s_in, py * s_in, pz * s_in)
        t_m, q, cal_digest = self.resolve_transform(source_frame, target_frame)
        rot = _quat_rotate(q, p_m)
        out_m = (t_m[0] + rot[0], t_m[1] + rot[1], t_m[2] + rot[2])
        s_out = 1.0 / _TO_METERS[out_unit]
        return {
            "frame": target_frame,
            "unit": out_unit,
            "point": {"x": round(out_m[0] * s_out, 9), "y": round(out_m[1] * s_out, 9), "z": round(out_m[2] * s_out, 9)},
            "calibrationDigest": cal_digest,
        }

    def transform_vector(
        self,
        vector: dict[str, float] | list[float],
        source_frame: str,
        target_frame: str,
    ) -> dict[str, Any]:
        """Rotate a free 3D vector (velocity, force, normal) without applying translation."""
        vx, vy, vz = self._parse_xyz(vector, "vector")
        _, q, cal_digest = self.resolve_transform(source_frame, target_frame)
        rot = _quat_rotate(q, (vx, vy, vz))
        return {
            "frame": target_frame,
            "vector": {"x": round(rot[0], 9), "y": round(rot[1], 9), "z": round(rot[2], 9)},
            "calibrationDigest": cal_digest,
        }

    def transform_pose(
        self,
        pose: dict[str, Any],
        source_frame: str,
        target_frame: str,
        *,
        unit: str = "m",
        target_unit: str | None = None,
    ) -> dict[str, Any]:
        """Transform a 6-DOF rigid pose ``{position: {x,y,z}, orientation: {x,y,z,w}|[qx,qy,qz,qw]}``."""
        if unit not in _TO_METERS:
            raise BhmsError("UNIT_MISMATCH", f"unsupported unit {unit!r}", field="unit", bound=list(_TO_METERS))
        out_unit = target_unit or unit
        if out_unit not in _TO_METERS:
            raise BhmsError("UNIT_MISMATCH", f"unsupported targetUnit {out_unit!r}", field="targetUnit", bound=list(_TO_METERS))
        if not isinstance(pose, dict):
            raise BhmsError("INVALID_ARGUMENT", "pose must be an object with position and orientation", field="pose")
        px, py, pz = self._parse_xyz(pose.get("position"), "pose.position")
        q_in = self._parse_quat(pose.get("orientation", (0.0, 0.0, 0.0, 1.0)), "pose.orientation")
        s_in = _TO_METERS[unit]
        p_m = (px * s_in, py * s_in, pz * s_in)
        t_m, q_tf, cal_digest = self.resolve_transform(source_frame, target_frame)
        pos_m, q_out = _compose(t_m, q_tf, p_m, q_in)
        s_out = 1.0 / _TO_METERS[out_unit]
        return {
            "frame": target_frame,
            "unit": out_unit,
            "pose": {
                "position": {
                    "x": round(pos_m[0] * s_out, 9),
                    "y": round(pos_m[1] * s_out, 9),
                    "z": round(pos_m[2] * s_out, 9),
                },
                "orientation": {
                    "x": round(q_out[0], 9),
                    "y": round(q_out[1], 9),
                    "z": round(q_out[2], 9),
                    "w": round(q_out[3], 9),
                },
            },
            "calibrationDigest": cal_digest,
        }

    def attach(self, server: Any) -> None:
        """Register ``io.bhms/frames.v1`` on a ``DeviceServer`` or ``Gateway``."""

        def _auth(ctx: Any) -> Any:
            return server.auth.authenticate(ctx) if hasattr(server, "auth") else server.authenticate(ctx)

        async def _list(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not p.can_read:
                raise BhmsError("UNAUTHORIZED", "listing spatial frames requires read scope")
            edges = self._all_edges()
            return {
                "frames": sorted({f for e in edges for f in (e.parent, e.child)}),
                "edges": [e.wire() for e in edges],
            }

        async def _set(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not p.admin:
                raise BhmsError("UNAUTHORIZED", "updating spatial calibration requires admin scope")
            if not isinstance(params, dict):
                raise BhmsError("INVALID_ARGUMENT", "params must be an object with parent, child, translation",
                                hint="send {parent, child, translation: [x,y,z], quaternion?: [x,y,z,w], unit?: 'm'}")
            for req in ("parent", "child", "translation"):
                if req not in params:
                    raise BhmsError("INVALID_ARGUMENT", f"missing required field {req!r}", field=req,
                                    hint="required fields: parent, child, translation")
            edge = self.set_transform(
                params["parent"],
                params["child"],
                params["translation"],
                params.get("quaternion", (0.0, 0.0, 0.0, 1.0)),
                unit=params.get("unit", "m"),
                ttl_s=params.get("ttlS"),
            )
            return {"edge": edge.wire()}

        async def _transform(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not p.can_read:
                raise BhmsError("UNAUTHORIZED", "transforming frames requires read scope")
            if not isinstance(params, dict):
                raise BhmsError("INVALID_ARGUMENT", "params must be an object",
                                hint="required fields: sourceFrame, targetFrame, point ({x,y,z}), optional unit")
            for req in ("point", "sourceFrame", "targetFrame"):
                if req not in params:
                    raise BhmsError("INVALID_ARGUMENT", f"missing required field {req!r}", field=req,
                                    hint="required fields: sourceFrame (str), targetFrame (str), point ({x,y,z}), optional unit ('m')")
            return self.transform_point(
                params["point"],
                params["sourceFrame"],
                params["targetFrame"],
                unit=params.get("unit", "m"),
                target_unit=params.get("targetUnit"),
            )

        async def _transform_pose(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not p.can_read:
                raise BhmsError("UNAUTHORIZED", "transforming poses requires read scope")
            if not isinstance(params, dict):
                raise BhmsError("INVALID_ARGUMENT", "params must be an object",
                                hint="required fields: sourceFrame, targetFrame, pose ({position, orientation})")
            for req in ("pose", "sourceFrame", "targetFrame"):
                if req not in params:
                    raise BhmsError("INVALID_ARGUMENT", f"missing required field {req!r}", field=req)
            return self.transform_pose(
                params["pose"],
                params["sourceFrame"],
                params["targetFrame"],
                unit=params.get("unit", "m"),
                target_unit=params.get("targetUnit"),
            )

        async def _transform_vector(params: Any, ctx: Any) -> dict[str, Any]:
            p = _auth(ctx)
            if not p.can_read:
                raise BhmsError("UNAUTHORIZED", "transforming vectors requires read scope")
            if not isinstance(params, dict):
                raise BhmsError("INVALID_ARGUMENT", "params must be an object",
                                hint="required fields: sourceFrame, targetFrame, vector ({x,y,z})")
            for req in ("vector", "sourceFrame", "targetFrame"):
                if req not in params:
                    raise BhmsError("INVALID_ARGUMENT", f"missing required field {req!r}", field=req)
            return self.transform_vector(params["vector"], params["sourceFrame"], params["targetFrame"])

        server.extension(
            FRAMES_EXT_KEY,
            self.capability,
            {
                f"{FRAMES_EXT_ID}/frames/list": _list,
                f"{FRAMES_EXT_ID}/frames/set": _set,
                f"{FRAMES_EXT_ID}/transform": _transform,
                f"{FRAMES_EXT_ID}/transform_pose": _transform_pose,
                f"{FRAMES_EXT_ID}/transform_vector": _transform_vector,
            },
        )


__all__ = [
    "FRAMES_EXT_ID",
    "FRAMES_EXT_KEY",
    "FrameEdge",
    "FramesExtension",
]
