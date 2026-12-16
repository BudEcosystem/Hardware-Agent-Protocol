"""Audit the three saved cup interfaces. Blender 4.5 LTS, dimensions in mm.

blender -b review/TriAct.blend --python-exit-code 1 -P cup_interface.py
The audit writes cup-interface.json beside the inspected file. It evaluates
saved meshes, including their modifiers. The source .blend is not changed.
"""

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree


class Shape:
    def __init__(self, name, verts, faces):
        self.name = name
        self.verts = np.asarray(verts, dtype=float)
        self.faces = faces
        if len(self.verts) < 4 or len(faces) < 4:
            raise ValueError(f"Empty mechanical component: {name}")
        self.lo = self.verts.min(axis=0)
        self.hi = self.verts.max(axis=0)
        self._tree = None

    @classmethod
    def from_object(cls, src):
        obj = src.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = obj.to_mesh()
        result = cls(
            src.name,
            [obj.matrix_world @ v.co for v in mesh.vertices],
            [tuple(p.vertices) for p in mesh.polygons],
        )
        obj.to_mesh_clear()
        return result

    @property
    def tree(self):
        if self._tree is None:
            self._tree = BVHTree.FromPolygons(self.verts, self.faces)
        return self._tree

    def at(self, x=0, y=0, z=0, angle=0):
        pts = self.verts
        if angle:
            a = math.radians(angle)
            rot = np.array(
                [
                    [math.cos(a), math.sin(a), 0],
                    [-math.sin(a), math.cos(a), 0],
                    [0, 0, 1],
                ]
            )
            pts = pts @ rot
        return Shape(self.name, pts + [x, y, z], self.faces)

    def intersects(self, other):
        if np.any(self.hi < other.lo - 0.0001) or np.any(other.hi < self.lo - 0.0001):
            return False
        if self.tree.overlap(other.tree):
            return True
        # For a connected part with disjoint boundaries, complete containment
        # requires containment of its AABB. Ray parity handles the bores.
        for a, b in ((self, other), (other, self)):
            if not (np.all(a.lo >= b.lo) and np.all(a.hi <= b.hi)):
                continue
            point = Vector(a.verts[0])
            direction = Vector((0.8817, 0.3297, 0.3378)).normalized()
            hits = 0
            for _ in range(500):
                loc, _, face, _ = b.tree.ray_cast(point, direction)
                if face is None:
                    break
                hits += 1
                point = loc + direction * 0.0001
            if hits % 2:
                return True
        return False


def require(condition, message):
    if not condition:
        raise ValueError(message)


def separated(moving, fixed, where):
    for a in moving:
        for b in fixed:
            if a.intersects(b):
                raise ValueError(f"{where}: {a.name} interferes with {b.name}")


def key_probe(x):
    # Ø1 mm pin with a straight +Y approach. Its inserted tip passes through
    # the eye; the exposed length extends 36 mm from the pod centreline.
    n = 32
    verts = [
        (
            x + 0.50 * math.cos(i * math.tau / n),
            y,
            14.65 + 0.50 * math.sin(i * math.tau / n),
        )
        for y in (-2.70, 36.0)
        for i in range(n)
    ]
    faces = [tuple(range(n)), tuple(reversed(range(n, 2 * n)))]
    faces += [(i, n + i, n + (i + 1) % n, (i + 1) % n) for i in range(n)]
    return Shape("release pin", verts, faces)


def check(cup, core, kind):
    # Registration matches the installed coarse receiver's -17 mm offset.
    offset = -17 if kind == "coarse" else 0
    items = [
        (o, Shape.from_object(o).at(z=offset))
        for o in cup.all_objects
        if o.type == "MESH" and o.get("assembly_group") == "Cup"
    ]
    fixed = [s for o, s in items if not o.get("cup_motion")]
    drawer = [s for o, s in items if o.get("cup_motion") == "keeper"]
    ball = next(s for o, s in items if o.get("cup_motion") == "detent")
    fork = next(p for p in drawer if p.name.endswith("captive fork"))
    receiver = next(p for p in fixed if p.name.endswith("integral keyed cup"))
    # The bridge, bearing decks and hex socket must form one mesh component.
    edges = Counter()
    neighbours = [set() for _ in receiver.verts]
    for face in receiver.faces:
        for a, b in zip(face, (*face[1:], face[0])):
            edges[tuple(sorted((a, b)))] += 1
            neighbours[a].add(b)
            neighbours[b].add(a)
    require(
        all(n == 2 for n in edges.values()),
        f"{kind}: open or nonmanifold receiver edge",
    )
    seen = {0}
    stack = [0]
    while stack:
        for v in neighbours[stack.pop()]:
            if v not in seen:
                seen.add(v)
                stack.append(v)
    require(len(seen) == len(neighbours), f"{kind}: disconnected receiver load path")
    stop = next(p for p in fixed if p.name.endswith("keeper stop pin"))
    hexkey = core["Output • positive drive hex"]
    head = core["Output • headed keeper post"]
    drive = list(core.values())
    thumb = next(p for p in drawer if p.name.endswith("keeper pull"))
    probe = key_probe((thumb.lo[0] + thumb.hi[0]) / 2)

    # Depress the spring plunger following the sphere's approach against
    # the circular seat edge; the extra 0.04 mm allows for the seat chamfer.
    def moving(dx):
        rim = max(0, min(0.76, 0.76 - dx))
        depression = min(
            0.36,
            max(0, math.sqrt(max(0, 0.78**2 - rim**2)) - 0.47 + (0.04 if dx else 0)),
        )
        return [p.at(x=dx) for p in drawer], ball.at(z=-depression)

    # Pin approach and removal are along Y. A single extruded capsule spans
    # the whole insertion sweep prior to radial pull.
    stopped_drawer, seated_ball = moving(0)
    separated(
        [probe], fixed + drive + stopped_drawer + [seated_ball], kind + " key approach"
    )
    separated(fixed + stopped_drawer + [seated_ball], drive, kind + " seated")
    for dx in np.linspace(0, 13.2, 67):
        sliding, detent = moving(dx)
        separated(sliding, fixed + drive + [detent], f"{kind} release at X={dx:.2f}")
        separated([detent], fixed + drive, f"{kind} spring travel at X={dx:.2f}")
        separated(
            [probe.at(x=dx)],
            sliding + fixed + drive + [detent],
            f"{kind} pin access at X={dx:.2f}",
        )

    # With the fork open, the cup can slide off the fixed drive. In use the
    # cup may stay on the knob and the unclamped pod withdraw outboard.
    open_drawer, open_ball = moving(13.2)
    for dz in np.linspace(0, -12, 61):
        separated(
            [p.at(z=dz) for p in fixed + open_drawer + [open_ball]],
            drive,
            f"{kind} removal at Z={dz:.2f}",
        )
    # Both sides of the hex must transmit torque, the fork must block axial
    # withdrawal, and the stroke pin must prevent an operator losing the fork.
    angles = {}
    for sign in (-1, 1):
        values = [i * 0.1 * sign for i in range(1, 81)]
        angle = next(
            (a for a in values if receiver.at(angle=a).intersects(hexkey)), None
        )
        require(angle is not None, f"{kind}: free spin in direction {sign}")
        angles[str(sign)] = round(angle, 2)
    axial = next(
        (
            round(i * 0.025, 3)
            for i in range(1, 48)
            if fork.at(z=-i * 0.025).intersects(head)
        ),
        None,
    )
    require(axial is not None and axial <= 0.4, f"{kind}: axial lock ineffective")
    require(fork.at(x=14.5).intersects(stop), f"{kind}: missing captive slide stop")
    # Count full rotations of the coupled output against the stationary stay
    # and casing, including the outward thumb grip and fitted keeper.
    stationary = [
        p
        for name, p in core.items()
        if name.startswith(
            ("Stay •", "Housing •", "Release • clutch selector", "Cable port")
        )
    ]
    for angle in range(0, 360, 3):
        separated(
            [p.at(angle=angle) for p in fixed + stopped_drawer + [seated_ball]],
            stationary,
            f"{kind} operating clearance at {angle}°",
        )
    return {
        "receiver_mesh_connected": True,
        "receiver_edges_each_bound_two_faces": True,
        "keeper_stroke_mm": 13.2,
        "release_pin_diameter_mm": 1.0,
        "release_positions": 67,
        "aligned_removal_mm": 12,
        "removal_positions": 61,
        "first_hex_contact_deg": angles,
        "first_axial_stop_mm": axial,
        "keeper_overtravel_stop_detected": True,
        "coupled_rotation_positions": 120,
        "radial_service_extent_mm": round(thumb.hi[0] + 13.2, 2),
    }


def main():
    path = Path(bpy.data.filepath)
    require(path.is_file(), "Open the saved model first.")
    active = bpy.context.window.scene
    tmp = bpy.data.scenes.new("Temporary cup verification")
    bpy.context.window.scene = tmp
    p = bpy.data.collections["Pod"]
    cups = {
        "small": bpy.data.collections["Cup.Small"],
        "fine": p,
        "coarse": bpy.data.collections["Cup.Coarse"],
    }
    try:
        for c in cups.values():
            tmp.collection.children.link(c)
        bpy.context.view_layer.update()
        core = {
            o.name: Shape.from_object(o)
            for o in p.all_objects
            if o.type == "MESH" and o.get("assembly_group") != "Cup"
        }
        results = {kind: check(c, core, kind) for kind, c in cups.items()}
    finally:
        bpy.context.window.scene = active
        bpy.data.scenes.remove(tmp)
    output = {
        "blend_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "cups": results,
        "scope": "Rigid nominal geometry at the stated sample spacing, stopped output clocked at the service opening. Reversed insertion follows the same aligned path. Checks the cartridge with its stay, the release pin and the cup. Installed fixture/tool access, detent force, fit to actual knobs, print tolerances, retention and torque under load require separate qualification.",
    }
    data = json.dumps(output, indent=2) + "\n"
    with NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        f.write(data)
    Path(f.name).replace(path.with_name("cup-interface.json"))
    print(data)


if __name__ == "__main__":
    main()
