"""Prepare purchased connector surfaces from the manufacturer's versioned STEP models."""

import argparse
import hashlib
import io
import json
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.Bnd import Bnd_Box
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.StlAPI import StlAPI_Writer
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

BASE = "https://content.norcomp.net/3d-drawings/step/"
PARTS = {
    "male": (
        "180-M44-113R001.STEP",
        "180-Myy-y13series/180-M44-11YR00Y.step.zip",
        "2adc981d94841299fd9784da94a4f528ecc190e8305d72a07d3991a84d1ab689",
    ),
    "socket": (
        "180-M44-203L001.STEP",
        "180-Myy-y03series/180-M44-20YL00Y.step.zip",
        "8e2daf295173c1e119e108f3dd407c406cd42f051b769d503cb0ba8b398457a5",
    ),
    "hood": (
        "959-025-030R121.STEP",
        "959series/959-025-030R121.STEP.zip",
        "489d7d1f8849afac8bd2d5cfda6b01a9417c5c46e5166f96d6b23b100e17e065",
    ),
}


def children(shape, kind):
    explorer = TopExp_Explorer(shape, kind)
    while explorer.More():
        yield explorer.Current()
        explorer.Next()


def bounds(shape):
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    return np.round([box.CornerMin().Coord(), box.CornerMax().Coord()], 5).tolist()


def prepare(directory):
    directory.mkdir(exist_ok=True, parents=True)
    rows = {}
    for name, (filename, address, expected) in PARTS.items():
        path = directory / filename
        if not path.is_file():
            with urlopen(BASE + address, timeout=45) as response:
                archive = ZipFile(io.BytesIO(response.read()))
            path.write_bytes(archive.read(filename))
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(
                f"{filename} has changed. Inspect its mating geometry before use."
            )
        reader = STEPControl_Reader()
        assert reader.ReadFile(str(path)) == IFSelect_RetDone
        reader.TransferRoots()
        shape = reader.OneShape()
        shells = list(children(shape, TopAbs_SHELL))
        assert len(shells) == (13 if name == "hood" else 1)
        record = dict(
            filename=filename,
            sha256=expected,
            source=BASE + address,
            bounds_mm=bounds(shape),
            shells_mm=[bounds(s) for s in shells],
        )
        if name != "hood":
            # Straight 0.6096 mm radius socket entrances and 0.3048 mm male pins.
            # Distinct coaxial half-cylinders collapse to one manufacturer contact.
            radius = 0.6096 if name == "socket" else 0.3048
            centers = set()
            for face in children(shape, TopAbs_FACE):
                surf = BRepAdaptor_Surface(TopoDS.Face(face))
                if surf.GetType() != GeomAbs_Cylinder:
                    continue
                cylinder = surf.Cylinder()
                if (
                    abs(cylinder.Radius() - radius) < 0.00005
                    and abs(cylinder.Axis().Direction().Z()) > 0.9999
                ):
                    centers.add(tuple(np.round(cylinder.Location().Coord()[:2], 5)))
            assert len(centers) == 44, (name, len(centers))
            record["contact_xy_mm"] = sorted(centers)
        for i, shell in enumerate(shells):
            BRepMesh_IncrementalMesh(shell, 0.045, False, 0.24, True)
            writer = StlAPI_Writer()
            writer.ASCIIMode = False
            assert writer.Write(shell, str(directory / f"{name}-{i:02}.stl"))
        rows[name] = record
    (directory / "geometry.json").write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="Local STEP and tessellation cache"
    )
    prepare(parser.parse_args().directory)
