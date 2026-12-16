"""Fixed overhead support concept for rack F. All coordinates are in arm-base mm."""

from dataclasses import dataclass
import csv
import json
from pathlib import Path


OUT = Path(__file__).resolve().parent / "generated/motor-harness/rack-f"
ROOF = 2120


@dataclass(frozen=True)
class Member:
    label: str
    low: tuple
    high: tuple
    axis: int | None
    wall: int = 3

    def mesh(self):
        """Closed hollow rectangular mesh, or a six-face solid for socket envelopes."""
        import itertools

        axis = self.axis if self.axis is not None else 2
        u, v = [a for a in range(3) if a != axis]
        vertices = []
        for inner, end in itertools.product(
            range(2 if self.axis is not None else 1), range(2)
        ):
            for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
                p = list(self.low)
                p[axis] = (self.low, self.high)[end][axis]
                for d, t in ((u, a), (v, b)):
                    p[d] = (
                        self.low[d] + inner * self.wall,
                        self.high[d] - inner * self.wall,
                    )[t]
                vertices.append(p)
        faces = []
        for a in range(4):
            b = (a + 1) % 4
            faces.append((a, b, b + 4, a + 4))
            if self.axis is not None:
                faces.extend(
                    [
                        (a + 8, a + 12, b + 12, b + 8),
                        (a, a + 8, b + 8, b),
                        (a + 4, b + 4, b + 12, a + 12),
                    ]
                )
        if self.axis is None:
            faces.extend([(3, 2, 1, 0), (4, 5, 6, 7)])
        if axis == 1:
            faces = [tuple(reversed(face)) for face in faces]
        return vertices, faces

    @property
    def length_mm(self):
        return None if self.axis is None else self.high[self.axis] - self.low[self.axis]


def members(anchors):
    for x in (-1000, 1000):
        for y in (-1000, 1000):
            yield Member(
                f"column-{x}-{y}", (x - 20, y - 20, 0), (x + 20, y + 20, ROOF), 2
            )
        yield Member(
            f"side-rail-{x}", (x - 20, -1020, ROOF), (x + 20, 1020, ROOF + 80), 1
        )
    # Neighboring drops share one 80 mm face. Each tube lands entirely on its rail.
    rail_y = (-820, -660, -210, 230, 410, 655, 790)
    for y in rail_y:
        yield Member(
            f"cross-rail-{y}", (-980, y - 40, ROOF), (980, y + 40, ROOF + 80), 0
        )
    for i, pair in enumerate(anchors, 1):
        for branch, (x, y, z) in zip(("motor", "feedback"), pair):
            label = f"J{i}-{branch}"
            assert min(abs(y - r) for r in rail_y) + 15 <= 40
            offset = {"J4-motor": -240, "J5-motor": -60}.get(label, 0)
            sx, sy = (x - 8, y - 8) if label == "J5-motor" else (x, y)
            if offset:
                # Side-entry socket on a butt-mounted horizontal arm. The measured
                # cable sweep occupies the straight vertical drop at J4.
                xx = x + offset
                yield Member(
                    label + "-arm",
                    (xx - 15, y - 15, z - 15),
                    (sx - 16, y + 15, z + 15),
                    0,
                )
                yield Member(
                    label + "-drop",
                    (xx - 15, y - 15, z + 15),
                    (xx + 15, y + 15, ROOF),
                    2,
                )
            else:
                yield Member(
                    label + "-drop", (x - 15, y - 15, z + 16), (x + 15, y + 15, ROOF), 2
                )
            # Bounding volume for the swiveling end fixture. Cable meets its own termination here.
            yield Member(
                label + "-socket",
                (sx - 16, sy - 16, z - 16),
                (sx + 16, sy + 16, z + 16),
                None,
            )


def export():
    import cadquery as cq

    anchors = json.loads((OUT / "installation.json").read_text())["anchors_mm"]
    assembly = cq.Assembly(name="F-overhead-support")
    parts = list(members(anchors))
    solids = {}
    with (OUT / "frame-bom.csv").open("w", newline="") as f:
        schedule = csv.writer(f)
        schedule.writerow(
            [
                "Member",
                "Section mm",
                "Length mm",
                "Min X",
                "Min Y",
                "Min Z",
                "Max X",
                "Max Y",
                "Max Z",
            ]
        )
        for p in parts:
            size = [b - a for a, b in zip(p.low, p.high)]
            block = cq.Solid.makeBox(*size, cq.Vector(*p.low))
            if p.axis is not None:
                inset = [0 if d == p.axis else p.wall for d in range(3)]
                bore_size = [s - 2 * i for s, i in zip(size, inset)]
                origin = [v + i for v, i in zip(p.low, inset)]
                block = block.cut(cq.Solid.makeBox(*bore_size, cq.Vector(*origin)))
                section = (
                    "x".join(str(int(s)) for d, s in enumerate(size) if d != p.axis)
                    + f"x{p.wall} RHS"
                )
            else:
                section = "32 mm swivel allowance"
            solids[p.label] = block
            assembly.add(block, name=p.label)
            schedule.writerow([p.label, section, p.length_mm, *p.low, *p.high])
    output = OUT / "stationary-frame.step"
    assembly.save(str(output))
    restored = cq.importers.importStep(str(output))
    assert len(restored.solids().vals()) == len(parts)
    # Compare actual coplanar wall faces to detect floating hangers or a tube ending inside a bore.
    from itertools import combinations

    contacts = []
    graph = {p.label: set() for p in parts}
    for p, q in combinations(parts, 2):
        overlaps = [
            min(a, b) - max(c, d) for a, b, c, d in zip(p.high, q.high, p.low, q.low)
        ]
        if min(overlaps) < 0 or sum(d > 0 for d in overlaps) < 2:
            continue
        assert min(overlaps) == 0, (p.label, q.label, "solid envelopes overlap")
        axis = overlaps.index(0)
        plane = max(p.low[axis], q.low[axis])

        def faces_at(name):
            faces = solids[name].Faces()
            return [
                f
                for f in faces
                if abs(f.Center().toTuple()[axis] - plane) < 1e-6
                and abs(f.normalAt().toTuple()[axis]) > 0.999
            ]

        area = sum(
            a.intersect(b).Area() for a in faces_at(p.label) for b in faces_at(q.label)
        )
        if area > 1e-5:
            graph[p.label].add(q.label)
            graph[q.label].add(p.label)
            contacts.append(dict(pair=[p.label, q.label], face_area_mm2=area))
    connected = {parts[0].label}
    while True:
        more = set().union(*(graph[n] for n in connected)) - connected
        if not more:
            break
        connected |= more
    assert len(connected) == len(parts)
    volume = sum(s.Volume() for s in solids.values())
    assert abs(sum(s.Volume() for s in restored.solids().vals()) - volume) < 0.01
    (OUT / "frame-cad.json").write_text(
        json.dumps(
            dict(
                reopened_solids=len(parts),
                connected=len(connected),
                contacting_faces=contacts,
                model_volume_mm3=volume,
                steel_mass_if_sockets_solid_kg=volume * 7850e-9,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    export()
