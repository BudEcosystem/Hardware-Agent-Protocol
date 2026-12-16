"""Nearest distance to the closed surfaces in the evaluated native, using VTK's static triangle index."""

import json
import numpy as np
import vtk
from vtk.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
from scipy.interpolate import CubicSpline
import math


class World:
    def __init__(self, directory, frame=350):
        self.p = directory
        self.s = json.loads((directory / f"scene-{frame}.json").read_text())
        # Individual transform-heavy core objects are retained for verification.
        self.solid = []
        self.meshes = np.load(
            directory / f"geometry-{frame}.npz"
            if (directory / f"geometry-{frame}.npz").is_file()
            else directory / "geometry-350.npz"
        )
        self.defs = {}
        self.box = np.array([])
        for n, root, h, m in self.s["rows"]:
            if h not in self.defs:
                if h + "v" not in self.meshes:
                    continue
                v = self.meshes[h + "v"]
                f = self.meshes[h + "f"]
                self.defs[h] = (v, f, v.min(axis=0), v.max(axis=0))
            v, f, lo, hi = self.defs[h]
            m = np.asarray(m)
            T = m[:3, :3]
            centre = T @ ((lo + hi) * 0.5) + m[:3, 3]
            ext = np.abs(T) @ ((hi - lo) * 0.5)
            self.solid.append((n, root, h, m, centre - ext, centre + ext))
        self.box = np.array([[k[4], k[5]] for k in self.solid])

    def index(self, lo, hi, mask=None):
        # Region prune only with conservative AABBs. Optionally restrict to a
        # named owner for break-out / insertion checks.
        keep = np.flatnonzero(
            np.all(self.box[:, 1] >= lo, axis=1) & np.all(self.box[:, 0] <= hi, axis=1)
        )
        vertices = []
        faces = []
        bound = []
        labels = []
        off = 0
        cells = 0
        for i in keep:
            n, root, h, m, *_ = self.solid[i]
            if mask and not mask(n, root):
                continue
            v, f, *_ = self.defs[h]
            v = np.asarray(v @ m[:3, :3].T + m[:3, 3], dtype=np.float32)
            # Triangles entirely beyond this region cannot define a clearance
            # within the region; distances furnished at its edge are truncated.
            if len(f) > 3000:
                clip = np.all(v.max(0) <= hi) & np.all(v.min(0) >= lo)
                if not clip:
                    vv = v[f]
                    hits = np.all(vv.max(1) >= lo, 1) & np.all(vv.min(1) <= hi, 1)
                    if not hits.any():
                        continue
                    f = f[hits]
            vertices.append(v)
            faces.append(f.astype(np.int64) + off)
            off += len(v)
            cells += len(f)
            bound.append(cells)
            labels.append((n, root))
        points = vtk.vtkPoints()
        points.SetData(numpy_to_vtk(np.vstack(vertices), deep=True))
        fs = np.vstack(faces)
        conn = numpy_to_vtkIdTypeArray(fs.flatten(), deep=True)
        ofs = numpy_to_vtkIdTypeArray(
            np.arange(0, len(fs) * 3 + 1, 3, dtype=np.int64), deep=True
        )
        polys = vtk.vtkCellArray()
        polys.SetData(ofs, conn)
        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetPolys(polys)
        tree = vtk.vtkStaticCellLocator()
        tree.SetDataSet(poly)
        tree.BuildLocator()
        return Field(tree, np.asarray(bound), labels)


class Field:
    def __init__(self, tree, widths, names):
        self.tree = tree
        self.ends = widths
        self.names = names

    def query(self, pts):
        close = [0.0, 0.0, 0.0]
        cid = vtk.reference(0)
        sub = vtk.reference(0)
        sq = vtk.reference(0.0)
        out = []
        ids = []
        vec = []
        for pt in np.asarray(pts):
            self.tree.FindClosestPoint(pt, close, cid, sub, sq)
            out.append(math.sqrt(float(sq)))
            ids.append(int(cid))
            vec.append(close.copy())
        idx = np.searchsorted(self.ends, np.array(ids), side="right")
        return np.asarray(out), np.asarray(vec), idx

    def at(self, p):
        d, col, ix = self.query([p])
        return d[0], self.names[ix[0]]


def smooth(points, interval=0.40, ends=None):
    a = np.asarray(points, float)
    s = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(a, axis=0), axis=1))]
    bc = (
        "natural"
        if ends is None
        else tuple((1, np.asarray(d, dtype=float) / np.linalg.norm(d)) for d in ends)
    )
    c = CubicSpline(s, a, axis=0, bc_type=bc)
    ss = np.linspace(0, s[-1], max(2, int(np.ceil(s[-1] / interval)) + 1))
    v = c(ss, 1)
    acc = c(ss, 2)
    r = np.linalg.norm(v, axis=1) ** 3 / np.maximum(
        np.linalg.norm(np.cross(v, acc), axis=1), 1e-12
    )
    return c(ss), r
