"""Static hanging motor/feedback extensions with measured-pose orbits and fixed support points."""

from dataclasses import dataclass
from itertools import combinations
import json
import math
from xml.etree import ElementTree as ET

import mujoco
import numpy as np
from scipy.optimize import brentq, least_squares
from scipy.spatial import cKDTree

from kit import CONTINUOUS_NM, Layout, ROOT, transform
from twin import build

DEST = ROOT / "generated/motor-harness"
BASE = ROOT / "layouts/guided-camera"
LIVE = ROOT / "workcell/results/camera-head"
STARTS = np.array([[-20, 224, 48], [20, 224, 48]])
# Design allocations for an unqualified moving extension pair.
RADII = (6.0, 5.0)
KG_M = (0.23, 0.13)
STEP = 6.0  # mm of arc length between clearance samples at most
BOOT_MM = 120.0
# Axis-aligned local bounds include screw heads, liners, shells and inline mates.
BOXES = {
    "post-ear-L": ((-61, 31, 24), (-35, 61, 34)),
    "post-ear-R": ((35, 31, 24), (61, 61, 34)),
    "bridge": ((-60, 48, 24), (60, 78, 34)),
    "deck": ((-35, 76, 24), (35, 224, 36)),
    "saddle": ((-39, 105, 24), (39, 117, 68)),
    "relief": ((-39, 212, 24), (39, 224, 60)),
}


@dataclass
class Span:
    points: np.ndarray
    force_n: np.ndarray
    min_radius_mm: float
    max_tension_n: float
    tangent: np.ndarray


def catenary(start, end, length, mass_kg_m):
    """Uniform flexible hanging lead. Sample at equal arc length, including both ends."""
    delta = end - start
    h, dz = np.linalg.norm(delta[:2]), delta[2]
    if h < 1e-6 or length <= np.linalg.norm(delta):
        raise ValueError("span cannot form a finite nonvertical hanging arc")
    horizontal = np.r_[delta[:2] / h, 0.0]
    ratio = np.sqrt((length - dz) * (length + dz)) / h
    u = brentq(lambda t: np.sinh(t) / t - ratio, 1e-10, 50)
    a = h / (2 * u)
    mid = np.arctanh(dz / length)
    u0, u1 = mid - u, mid + u
    arc = np.linspace(0, length, 1 + math.ceil(length / STEP))
    s = np.arcsinh(np.sinh(u0) + arc / a)
    pts = start + (a * (s - u0))[:, None] * horizontal
    pts[:, 2] += a * (np.cosh(s) - np.cosh(u0))
    assert np.linalg.norm(pts[-1] - end) < 1e-5
    v = horizontal + np.array([0, 0, np.sinh(u0)])
    weight = mass_kg_m * 9.81 / 1000
    load = weight * a * v
    remote = -weight * a * (horizontal + np.array([0, 0, np.sinh(u1)]))
    assert np.allclose(load + remote, [0, 0, -weight * length], atol=1e-8)
    low = np.clip(0.0, u0, u1)
    return Span(
        pts,
        load,
        a * np.cosh(low) ** 2,
        max(np.linalg.norm(load), np.linalg.norm(remote)),
        v / np.linalg.norm(v),
    )


def guided_drop(start, axis, end, length, kg_m):
    """Match the tangent of a fixed-length constant-curvature boot to a gravity span."""
    seed = catenary(start, end, length, kg_m)
    arc = np.linspace(0.0, BOOT_MM, 1 + math.ceil(BOOT_MM / STEP))

    def boot(tangent, stations):
        angle = np.arccos(np.clip(axis @ tangent, -1.0, 1.0))
        normal = tangent - axis * (axis @ tangent)
        normal /= max(1e-12, np.linalg.norm(normal))
        phi = stations * angle / BOOT_MM
        offsets = np.outer(stations * np.sinc(phi / np.pi), axis) + np.outer(
            stations * phi * 0.5 * np.sinc(phi / (2 * np.pi)) ** 2, normal
        )
        return start + offsets, angle

    def endpoint(parameters):
        az, lam, loga = parameters
        horizontal = np.array([np.cos(az), np.sin(az), 0.0])
        tangent = horizontal * np.cos(lam) + [0, 0, np.sin(lam)]
        origin = boot(tangent, np.array([BOOT_MM]))[0][0]
        a = np.exp(loga)
        s0 = np.tan(lam)
        s1 = s0 + (length - BOOT_MM) / a
        estimated = origin + a * (np.arcsinh(s1) - np.arcsinh(s0)) * horizontal
        estimated[2] += a * (np.hypot(1, s1) - np.hypot(1, s0))
        return estimated - end

    t = seed.tangent
    a = np.linalg.norm(seed.force_n[:2]) / (kg_m * 9.81 / 1000)
    initial = [np.arctan2(t[1], t[0]), np.arcsin(t[2]), np.log(a)]
    bound = np.pi / 2 - 1e-6
    result = least_squares(
        endpoint,
        initial,
        bounds=([-np.inf, -bound, -8], [np.inf, bound, 20]),
        max_nfev=65,
    )
    if np.linalg.norm(result.fun) > 1e-4:
        raise ValueError("boot and gravity span have no converged tangent")
    az, lam, _ = result.x
    tangent = np.array(
        [np.cos(az) * np.cos(lam), np.sin(az) * np.cos(lam), np.sin(lam)]
    )
    curve, angle = boot(tangent, arc)
    free = catenary(curve[-1], end, length - BOOT_MM, kg_m)
    assert np.linalg.norm(free.tangent - tangent) < 2e-5
    free.points = np.vstack([curve[:-1], free.points])
    free.min_radius_mm = min(free.min_radius_mm, BOOT_MM / max(angle, 1e-10))
    free.tangent = axis
    return free, curve, np.degrees(angle)


def points(frame, local):
    return np.asarray(local) @ frame[:3, :3].T + frame[:3, 3]


def json_at(path):
    return json.loads(path.read_text())


def checkpoints():
    center = json_at(LIVE / "zeiss-sweep-live/center.json")
    loaded = json_at(ROOT / "generated/camera-head/compact-motion.json")["hms"]
    roll = json_at(LIVE / "elastic-live/roll.json")
    return {
        "centering": (
            "six-axis-360-ace",
            [
                np.zeros(6),
                center["dock_joints"],
                *[
                    c["joints_deg"]
                    for c in center["calls"]
                    if c["name"] == "place_camera_xy"
                ],
            ],
            [0] * 3,
        ),
        "two-link-roll": (
            "six-axis-180-2link-ace",
            [
                np.zeros(6),
                *[
                    c["observation"]["value"]
                    for c in roll["calls"]
                    if c["name"] == "index_camera"
                ],
            ],
            [0] * 3,
        ),
        "loaded": (
            "six-axis-360-ace",
            [loaded["start_deg"], loaded["observed_deg"]],
            loaded["force_n"],
        ),
    }


def poses(stations, deg=2.0):
    yield np.asarray(stations[0], float)
    for a, b in zip(stations, stations[1:]):
        count = max(1, math.ceil(max(abs(np.subtract(a, b))) / deg))
        yield from np.linspace(a, b, count + 1)[1:]


def carrier_frames(layout, q, clocks):
    joints = [
        f
        for f, (kind, _) in zip(layout.frames(q)[0], layout.modules)
        if kind == "joint"
    ]
    return [f @ transform(roll_z=90 * k) for f, k in zip(joints, clocks)]


def fixture_model(layout, clocks, *, fixed_boxes=(), include_harness_mass=True):
    xml, _ = build(layout, include_harness_mass=include_harness_mass)
    root = ET.fromstring(xml)
    for name, low, high in fixed_boxes:
        lower, upper = np.array(low), np.array(high)
        ET.SubElement(root.find("worldbody"), "geom", name=name, type="box",
                      size=" ".join(map(str, (upper - lower) / 2000)),
                      pos=" ".join(map(str, (upper + lower) / 2000)),
                      contype="0", conaffinity="0")
    indices = [i for i, (p, _) in enumerate(layout.modules) if p == "joint"]
    for axis, (i, k) in enumerate(zip(indices, clocks)):
        stator = root.find(f".//body[@name='joint{i}']")
        carrier = ET.SubElement(
            stator, "body", name=f"carrier{axis}", euler=f"0 0 {90 * k}"
        )
        for name, (lo, hi) in BOXES.items():
            lo, hi = np.array(lo), np.array(hi)
            ET.SubElement(
                carrier,
                "geom",
                name=f"H{axis}-{name}",
                type="box",
                size=" ".join(map(str, (hi - lo) / 2000)),
                pos=" ".join(map(str, (lo + hi) / 2000)),
                mass="0",
                contype="0",
                conaffinity="0",
            )
        for channel, (x, _, _) in enumerate(STARTS):
            for name, r, y, dy in (
                ("coupling", 13, 140, 60),
                ("outlet", RADII[channel], 212, 12),
            ):
                ET.SubElement(
                    carrier,
                    "geom",
                    name=f"H{axis}-{name}{channel}",
                    type="cylinder",
                    euler="90 0 0",
                    size=f"{r / 1000} {dy / 1000}",
                    pos=f"{x / 1000} {y / 1000} .048",
                    mass="0",
                    contype="0",
                    conaffinity="0",
                )
    m = mujoco.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"))
    ids = [(g, m.geom(g).name) for g in range(m.ngeom)]
    pairs = []
    for g, name in ids:
        if not name.startswith("H"):
            continue
        host = int(name[1])
        for j, other in ids:
            if other.startswith("H"):
                if host >= int(other[1]):
                    continue
            elif other == f"m{indices[host]}g0":
                continue  # own stator fit checked in STEP
            pairs.append((g, j))
    return m, pairs


def geom_gap(m, d, i, cloud):
    """Signed distances from world mm points to the box/cylinder/plane envelopes used by the twin."""
    kind = m.geom_type[i]
    if kind == mujoco.mjtGeom.mjGEOM_PLANE:
        return cloud[:, 2]
    xyz = (cloud - 1000 * d.geom_xpos[i]) @ d.geom_xmat[i].reshape(3, 3)
    size = m.geom_size[i] * 1000
    if kind == mujoco.mjtGeom.mjGEOM_CYLINDER:
        excess = np.stack(
            [np.hypot(xyz[:, 0], xyz[:, 1]) - size[0], abs(xyz[:, 2]) - size[1]], axis=1
        )
    else:
        assert kind == mujoco.mjtGeom.mjGEOM_BOX
        excess = abs(xyz) - size
    return np.linalg.norm(np.maximum(excess, 0), axis=1) + np.minimum(
        excess.max(axis=1), 0
    )


def possible_cloud_clearances(model, data, geom, lows, highs, allowances, best):
    """Discard clouds whose enclosing box cannot improve the signed clearance minimum."""
    if model.geom_type[geom] == mujoco.mjtGeom.mjGEOM_PLANE:
        return lows[:, 2] - allowances <= best + 1e-9
    size = model.geom_size[geom] * 1000
    if model.geom_type[geom] == mujoco.mjtGeom.mjGEOM_CYLINDER:
        size = np.array([size[0], size[0], size[1]])
    half_extent = np.abs(data.geom_xmat[geom].reshape(3, 3)) @ size
    center = data.geom_xpos[geom] * 1000
    gap = np.maximum(0, np.maximum(center - half_extent - highs, lows - center - half_extent))
    lower = np.linalg.norm(gap, axis=1)
    # Overlapping boxes can contain a negative signed distance.
    return (lower <= 1e-9) | (lower - allowances <= best + 1e-9)


def anchors_and_lengths(
    layout, clocks, rise, margin, guide=False, include_loaded=False
):
    refs = carrier_frames(layout, [0] * 6, clocks)
    origins = np.array([points(f, STARTS) for f in refs])
    anchors = origins.copy()
    for i, f in enumerate(refs):
        anchors[i] += f[:3, 1] * 420 + [0, 0, rise]
        if guide:
            # Separate the two fixed terminations in world X even when local X is vertical.
            sign = -1 if f[0, 0] < -0.5 else 1
            anchors[i, :, 0] += np.array([-90.0, 90.0]) * sign
    # Fix each cut length once, using the optical jobs only. Loaded travel is a separate challenge.
    lengths = np.linalg.norm(anchors - origins, axis=2)
    for name, (model, stations, _) in checkpoints().items():
        if name == "loaded" and not include_loaded:
            continue
        arrangement = Layout.read(BASE / (model + ".json"))
        for q in poses(stations):
            frames = carrier_frames(arrangement, q, clocks)
            guide_length = BOOT_MM if guide else 0
            p = np.array([points(f, STARTS) + guide_length * f[:3, 1] for f in frames])
            lengths = np.maximum(
                lengths, guide_length + np.linalg.norm(anchors - p, axis=2)
            )
    return anchors, np.ceil((lengths + margin) / 5) * 5


class ClearancePairs:
    """Preserve the exhaustive minimum while skipping distant bounded geometry."""

    def __init__(self, model, pairs):
        self.pairs = np.asarray(pairs, dtype=int).reshape(-1, 2)
        a, b = self.pairs.T
        self.radii = model.geom_rbound[a] + model.geom_rbound[b]
        self.plane = (model.geom_type[a] == mujoco.mjtGeom.mjGEOM_PLANE) | (
            model.geom_type[b] == mujoco.mjtGeom.mjGEOM_PLANE
        )

    def nearest(self, model, data, cap, previous_mm):
        if not len(self.pairs):
            return None
        threshold = min(cap, max(0.0, previous_mm / 1000))
        a, b = self.pairs.T
        delta = data.geom_xpos[a] - data.geom_xpos[b]
        nearby = self.plane | (
            np.einsum("ij,ij->i", delta, delta) <= (self.radii + threshold + 1e-10) ** 2
        )
        # mj_geomDistance returns the cap when every pair is distant. Preserve
        # the original first pair for that initial tied minimum.
        if previous_mm == np.inf:
            nearby[0] = True
        result = None
        best = previous_mm
        for i, j in self.pairs[nearby].tolist():
            mm = 1000 * mujoco.mj_geomDistance(model, data, i, j, cap, None)
            if mm < best:
                best = mm
                result = mm, i, j
        return result


class Inspection:
    def __init__(
        self, layout, clocks, anchors, lengths, tool_n, guide=False, installation=None
    ):
        self.guide = guide
        self.installation = installation
        self.spacing = 2.0 if installation and "sleeves" in installation else STEP
        self.rod_cache = {}
        self.unformed = 0
        self.layout, self.clocks, self.anchors, self.lengths = (
            layout,
            clocks,
            anchors,
            lengths,
        )
        self.frame_boxes = (installation or {}).get("stationary_boxes_mm", [])
        self.m, self.pairs = fixture_model(layout, clocks, fixed_boxes=self.frame_boxes, include_harness_mass=False)
        self.frame_ids = {self.m.geom(name).id for name, _, _ in self.frame_boxes}
        self.arm_ids = [g for g in range(self.m.ngeom) if g not in self.frame_ids]
        self.frame_pairs = [(g,h) for g in self.frame_ids for h in self.arm_ids
                            if self.m.geom(h).name != "table"]
        self.pairs = [(g,h) for g,h in self.pairs if h not in self.frame_ids]
        self.frame_clearance = ClearancePairs(self.m, self.frame_pairs)
        self.carrier_clearance = ClearancePairs(self.m, self.pairs)
        self.frame_bounds = [(name,np.asarray(lo),np.asarray(hi)) for name,lo,hi in self.frame_boxes]
        self.d = mujoco.MjData(self.m)
        self.hardware = json_at(DEST / "carrier.json")["support"]
        self.tool_n = np.array(tool_n)
        self.extrema = {}
        self.scene = None
        self.poses = 0

    def track(self, name, value, detail, high=False):
        previous = self.extrema.get(name)
        if previous is None or (
            value > previous["value"] if high else value < previous["value"]
        ):
            self.extrema[name] = dict(
                value=float(value), where=detail, pose_index=self.poses
            )

    def rod(self, label, start, tangent, end, length, wire):
        from harness_elastic import elastic_span
        from harness_sleeve import installed_sleeve

        # A stator whose upstream joints have stayed fixed retains exactly the same local boundary.
        key = (tuple(start), tuple(tangent))
        previous = self.rod_cache.get(label)
        if previous and previous[0] == key:
            return previous[1]
        spec = self.installation["sleeves"]
        material = spec["by_lead"][label] if "by_lead" in spec else spec
        try:
            line, row = elastic_span(
                start,
                tangent,
                end,
                length,
                wire,
                spec["rod_mesh_mm"],
                material["cable_ei_nmm2"],
                material["boot_modulus_mpa"],
                installed_sleeve(self.installation, label),
                fast=True,
                previous_tangents=previous[2] if previous else None,
            )
        except ValueError as exc:
            raise ValueError(
                f"motor harness {label} equilibrium rejected: {exc}"
            ) from exc
        n = math.ceil(row["segment_length_mm"] / self.spacing)
        fractions = np.arange(n) / n
        samples = (
            line[:-1, None] + fractions[None, :, None] * np.diff(line, axis=0)[:, None]
        ).reshape(-1, 3)
        span = Span(
            np.vstack((samples, line[-1])),
            np.asarray(row["force_on_clamp_n"]),
            row["min_radius_mm"],
            row["max_support_n"],
            tangent,
        )
        result = span, np.asarray(row["moment_on_clamp_nmm"]) / 1000
        self.rod_cache[label] = (
            key,
            result,
            np.diff(line, axis=0) / row["segment_length_mm"],
        )
        return result

    def check_stationary_frame(self, spans):
        previous = self.extrema.get("arm_to_frame_mm", {}).get("value", np.inf)
        hit = self.frame_clearance.nearest(self.m, self.d, 0.25, previous)
        if hit is not None:
            gap, g, h = hit
            self.track("arm_to_frame_mm", gap, [self.m.geom(h).name, self.m.geom(g).name])
        for label,_,wire,span in spans:
            low,high = span.points.min(axis=0),span.points.max(axis=0)
            radius = RADII[wire] + 3 + self.spacing/2
            for name,lo,hi in self.frame_bounds:
                if name == label+"-socket":
                    # The swivel physically terminates this lead at its registered anchor.
                    continue
                bound = np.maximum(0,np.maximum(lo-high,low-hi))
                best = self.extrema.get("lead_to_frame_mm",{}).get("value",np.inf)
                if bound.any() and np.linalg.norm(bound)-radius >= best:
                    continue
                diff = np.maximum(lo-span.points,span.points-hi)
                signed = np.linalg.norm(np.maximum(diff,0),axis=1)+np.minimum(diff.max(axis=1),0)
                self.track("lead_to_frame_mm",signed.min()-radius,[label,name])

    def sample(self, q):
        m, d = self.m, self.d
        d.qpos[:] = np.radians(q)
        mujoco.mj_forward(m, d)
        frames = carrier_frames(self.layout, q, self.clocks)
        origins = np.array([f[:3, 3] for f in frames]) / 1000
        axes = np.array([f[:3, 2] for f in frames])
        required = d.qfrc_bias.copy()

        self.span_effort = np.zeros(6)
        self.clamp_wrenches = {}

        def load(at, force, upstream, suspended=False):
            moments = np.cross(at / 1000 - origins[:upstream], force)
            effort = -np.sum(moments * axes[:upstream], axis=1)
            required[:upstream] += effort
            if suspended:
                self.span_effort[:upstream] += effort

        tip = d.site("tcp")
        load(
            tip.xpos * 1000 + tip.xmat.reshape(3, 3)[:, 2] * self.layout.load_offset_mm,
            self.tool_n,
            6,
        )
        self.track(
            "stock_holding_nm", max(abs(required)), "before external harness", True
        )
        previous = self.extrema.get("carrier_clearance_mm", {}).get("value", np.inf)
        hit = self.carrier_clearance.nearest(m, d, 0.2, previous)
        if hit is not None:
            gap, i, j = hit
            self.track("carrier_clearance_mm", gap, [m.geom(i).name, m.geom(j).name])
        spans = []
        for i, f in enumerate(frames):
            # Keep the original unallocated allowances. Add carrier, four estimated connector shells
            # and two co-moving actuator-side 1.1 m leads at a specified mass centroid.
            for mass, local in (
                (self.hardware["mass_kg"], np.array(self.hardware["center_m"]) * 1000),
                (0.4, [0, 140, 48]),
                (1.1 * sum(KG_M), [0, 85, 55]),
            ):
                load(points(f, local), np.array([0, 0, -9.81 * mass]), i)
            if i == 4 and self.layout.retainer:
                delta = self.layout.retainer["carrier_delta"]
                load(points(f, 1000*np.asarray(delta["center_m"])),
                     np.array([0, 0, -9.81 * delta["mass_kg"]]), i)
            for k, start in enumerate(points(f, STARTS)):
                label = f"J{i + 1}-" + ("motor", "feedback")[k]
                end = self.anchors[i, k]
                length = self.lengths[i, k]
                self.track(
                    "chord_reserve_mm", length - np.linalg.norm(end - start), label
                )
                if length <= np.linalg.norm(end - start):
                    continue
                if self.installation and "sleeves" in self.installation:
                    s, moment_nm = self.rod(label, start, f[:3, 1], end, length, k)
                    self.clamp_wrenches[label] = (start, s.force_n, moment_nm)
                    load(start, s.force_n, i, True)
                    effort = -axes[:i] @ moment_nm
                    required[:i] += effort
                    self.span_effort[:i] += effort
                elif self.guide:
                    try:
                        s, boot, turn = guided_drop(
                            start, f[:3, 1], end, length, KG_M[k]
                        )
                    except ValueError:
                        self.unformed += 1
                        continue
                    self.track("boot_bend_deg", turn, label, True)
                    load(boot[-1], s.force_n, i, True)
                    # 15 g boot allowance in addition to the enclosed cable segment.
                    weight = (0.015 + BOOT_MM / 1000 * KG_M[k]) * 9.81
                    load(
                        ((boot[:-1] + boot[1:]) / 2).mean(axis=0),
                        np.array([0, 0, -weight]),
                        i,
                        True,
                    )
                else:
                    s = catenary(start, end, length, KG_M[k])
                    self.clamp_wrenches[label] = (start, s.force_n, moment_nm)
                    load(start, s.force_n, i, True)
                self.track("bend_radius_mm", s.min_radius_mm, label)
                self.track("support_tension_n", s.max_tension_n, label, True)
                angle = np.degrees(np.arccos(np.clip(s.tangent @ f[:3, 1], -1, 1)))
                self.track("departure_angle_deg", angle, label, True)
                spans.append((label, i, k, s))
        if self.frame_boxes:
            self.check_stationary_frame(spans)
        lows = np.asarray([span.points.min(axis=0) for _, _, _, span in spans]).reshape(-1, 3)
        highs = np.asarray([span.points.max(axis=0) for _, _, _, span in spans]).reshape(-1, 3)
        allowances = np.array([RADII[k] + (3 if self.guide else 0) + self.spacing/2 for _, _, k, _ in spans])
        for g in self.arm_ids:
            n = m.geom(g).name
            best = self.extrema.get("drop_to_solid_mm", {}).get("value", math.inf)
            possible = possible_cloud_clearances(m, d, g, lows, highs, allowances, best)
            tested = [
                (label, k, s) for keep, (label, i, k, s) in zip(possible, spans)
                if keep and not n.startswith(f"H{i}-")
            ]
            if not tested:
                continue
            clouds = [s.points for _, _, s in tested]
            gaps = geom_gap(m, d, g, np.concatenate(clouds))
            for (label, k, s), v in zip(
                tested, np.split(gaps, np.cumsum([len(p) for p in clouds[:-1]]))
            ):
                self.track(
                    "drop_to_solid_mm",
                    v.min() - RADII[k] - (3 if self.guide else 0) - self.spacing / 2,
                    [label, n],
                )
        for label, i, k, s in spans:
            # Own jacket clamp is intentional contact. Check outgoing span stays beyond its exit plane.
            forward = (s.points - s.points[0]) @ frames[i][:3, 1]
            self.track("own_exit_return_mm", min(forward), label)
        trees = {label: cKDTree(s.points) for label, _, _, s in spans}
        for (na, _, ka, sa), (nb, _, kb, sb) in combinations(spans, 2):
            # Only a nearer point can change the recorded minimum clearance.
            allowance = RADII[ka] + RADII[kb] + (6 if self.guide else 0) + self.spacing
            best = self.extrema.get("drop_to_drop_mm", {}).get("value", math.inf)
            limit = np.nextafter(max(0.0, best + allowance), math.inf)
            distance = trees[na].query(sb.points, distance_upper_bound=limit)[0].min()
            if not np.isfinite(distance):
                continue
            self.track(
                "drop_to_drop_mm",
                distance
                - RADII[ka]
                - RADII[kb]
                - (6 if self.guide else 0)
                - self.spacing,
                [na, nb],
            )
        self.last_required = required if len(spans) == 12 else None
        if len(spans) == 12:
            self.track(
                "installed_holding_nm",
                max(abs(required)),
                int(np.argmax(abs(required))) + 1,
                True,
            )
        self.scene = dict(
            joints_deg=list(q), spans={n: s.points.tolist() for n, _, _, s in spans}
        )
        self.poses += 1

    def result(self):
        e = {n: r["value"] for n, r in self.extrema.items()}
        checks = dict(
            span_solution=self.unformed == 0 and e["chord_reserve_mm"] > 0,
            length=e["chord_reserve_mm"] > 0,
            rigid_clearance=e["carrier_clearance_mm"] >= 3,
            drop_clearance=e.get("drop_to_solid_mm", -math.inf) >= 3,
            branch_separation=e.get("drop_to_drop_mm", -math.inf) >= 3,
            exits_outward=e.get("own_exit_return_mm", -math.inf) >= -1e-8,
            bend=e.get("bend_radius_mm", -math.inf) >= 100,
            tension=e.get("support_tension_n", math.inf) <= 10,
            straight_clamp_departure=e.get("departure_angle_deg", math.inf) <= 5,
            static_drive_margin=e.get("installed_holding_nm", math.inf)
            <= CONTINUOUS_NM / 2
            and e["chord_reserve_mm"] > 0
            and self.unformed == 0,
        )
        if self.frame_boxes:
            checks["stationary_frame"] = min(e.get("lead_to_frame_mm", -math.inf), e["arm_to_frame_mm"]) >= 3
        return dict(
            unformed_boot_spans=self.unformed,
            sampled_poses=self.poses,
            checks=checks,
            all_pass=all(checks.values()),
            extrema=self.extrema,
        )


class RouteMonitor:
    """One private monitor per simulated move. Static cable reactions are held between samples."""

    def __init__(self, layout, tool_n, *, sample_step_deg=1.0):
        self.sample_step_deg = sample_step_deg
        conf = layout.harness
        self.layout = layout
        self.clocks = conf["clocks"]
        self.anchors = np.asarray(conf["anchors_mm"])
        self.lengths = np.asarray(conf["lengths_mm"])
        self.audit = Inspection(
            layout,
            self.clocks,
            self.anchors,
            self.lengths,
            tool_n,
            True,
            self.layout.harness,
        )
        self.last = None

    def chord_check(self, q):
        frames = carrier_frames(self.layout, q, self.clocks)
        outlets = np.array([points(f, STARTS) for f in frames])
        residual = self.lengths - np.linalg.norm(self.anchors - outlets, axis=2)
        if residual.min() <= 0:
            i, k = np.unravel_index(residual.argmin(), residual.shape)
            raise ValueError(
                f"motor harness J{i + 1} {('motor', 'feedback')[k]} exceeds its free length by {-residual[i, k]:.1f} mm"
            )

    def observe(self, q, force=False):
        """Report the noncontact solution and accumulated engineering checks for this path."""
        self.chord_check(q)
        if force or self.last is None or np.max(abs(q - self.last)) >= self.sample_step_deg:
            self.audit.sample(q)
            self.report = self.audit.result()
            self.last = np.array(q, copy=True)
        return -self.audit.span_effort, self.report

    def reaction(self, q, force=False):
        effort, report = self.observe(q, force)
        if not report["all_pass"]:
            failed = [k for k,v in report["checks"].items() if not v]
            raise ValueError("motor harness route rejected: " + ", ".join(failed))
        return effort


def write_revised_installation(installation):
    from copy import deepcopy
    from dataclasses import asdict
    from harness_sleeve import LONG, LONG_LEADS

    for revision, anchor, length in (
        ("b", [9.0, 644.0, 1155.0], 525.0),
        ("c", [-16.0, 644.0, 1030.0], 505.0),
        ("d", [-16.0, 644.0, 1030.0], 505.0),
        ("e", [-16.0, 644.0, 1030.0], 505.0),
    ):
        revised = deepcopy(installation)
        revised["revision"] = "motor-rack-" + revision.upper()
        revised["anchors_mm"][5][0] = anchor
        revised["lengths_mm"][5][0] = length
        if revision in ("d", "e"):
            for axis, wire, x_shift, z_shift, cut in (
                (3, 0, -70, -100, 560),
                (3, 1, 80, -60, 560),
                (4, 0, -70, -100, 510),
                (4, 1, 0, -100, 535),
                (5, 1, 35, -60, 525),
            ):
                anchor = revised["anchors_mm"][axis][wire]
                anchor[0] += x_shift
                anchor[2] += z_shift
                revised["lengths_mm"][axis][wire] = cut
            revised["sleeves"] = dict(
                long_section=asdict(LONG),
                long_leads=LONG_LEADS,
                cable_ei_nmm2=5000,
                boot_modulus_mpa=8,
                rod_mesh_mm=12,
            )
        if revision == "e":
            revised["lengths_mm"][1][1] = 548.0
            revised["lengths_mm"][4][1] = 523.0
            revised["lengths_mm"][5][1] = 522.0
        directory = DEST / ("rack-" + revision)
        directory.mkdir(exist_ok=True)
        (directory / "installation.json").write_text(
            json.dumps(revised, indent=2) + "\n"
        )


def main():
    specs = checkpoints()
    layout = Layout.read(BASE / "six-axis-360-ace.json")
    report = {}
    for name, clocks, rise, margin in (
        ("side-rack", [0] * 6, 280, 30),
        ("high-rack", [2, 0, 0, 2, 0, 2], 480, 20),
        ("split-guide", [0] * 6, 250, 15),
        ("long-drops", [0] * 6, 250, 15),
    ):
        guide = name in ("split-guide", "long-drops")
        anchors, lengths = anchors_and_lengths(
            layout, clocks, rise, margin, guide, name == "long-drops"
        )
        cases = {}
        for task, (model, stations, load) in specs.items():
            inspector = Inspection(
                Layout.read(BASE / (model + ".json")),
                clocks,
                anchors,
                lengths,
                load,
                guide,
            )
            for q in poses(stations):
                inspector.sample(q)
            cases[task] = inspector.result()
            if task == "centering" and name == "split-guide":
                (DEST / (name + "-scene.json")).write_text(
                    json.dumps(inspector.scene, separators=(",", ":")) + "\n"
                )
        report[name] = dict(
            clocks=clocks,
            anchor_xyz_mm=anchors.tolist(),
            free_lengths_mm=lengths.tolist(),
            cases=cases,
        )
        print(
            name,
            {
                task: {n: round(s["value"], 2) for n, s in row["extrema"].items()}
                for task, row in cases.items()
            },
            flush=True,
        )
    selected = report["split-guide"]
    assert all(
        selected["cases"][key]["all_pass"] for key in ("centering", "two-link-roll")
    )
    installation = dict(
        revision="motor-rack-A",
        clocks=selected["clocks"],
        anchors_mm=selected["anchor_xyz_mm"],
        lengths_mm=selected["free_lengths_mm"],
        carrier=json_at(DEST / "carrier.json")["support"],
        connector_kg=0.4,
        connector_center_mm=[0, 140, 48],
        stowed_kg=1.1 * sum(KG_M),
        stowed_center_mm=[0, 85, 55],
        registered_module_prefix=[list(row) for row in layout.modules],
    )
    (DEST / "installation.json").write_text(json.dumps(installation, indent=2) + "\n")
    write_revised_installation(installation)
    (DEST / "routes.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    main()
