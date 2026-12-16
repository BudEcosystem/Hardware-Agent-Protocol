"""Fit the installed tool's CAD mass properties to the CHD microscope twin."""

from hashlib import sha256
import json
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
from joint_mount_chd_roboflex_trial import CatalogMount, DEST

PROPERTIES = DEST / "installed-hardware/pickup-properties.json"


def pickup_sources():
    return {p.name: p for p in (Path(__file__), PROPERTIES)}


def properties():
    return json.loads(PROPERTIES.read_bytes())


class PickupMount(CatalogMount):
    def mass_scene(self, xml, layout):
        root = ET.fromstring(super().mass_scene(xml, layout))
        flange = root.find(".//body[@name='flange']")
        payload = flange.find("geom[@name='payload']")
        if payload is None or flange.find("inertial") is not None:
            raise ValueError("expected the reference flange payload sphere")
        source = properties()
        inertia = np.asarray(source["inertia_kgm2"])

        def vec(values):
            return " ".join(format(x, ".17g") for x in values)

        payload.set("mass", "0")
        ET.SubElement(
            flange,
            "inertial",
            mass=str(source["mass_kg"]),
            pos=vec(np.array(source["center_mm"]) * 0.001),
            fullinertia=vec(inertia[[0, 1, 2, 0, 0, 1], [0, 1, 2, 1, 2, 2]]),
        )
        out = ET.tostring(root, encoding="unicode")
        if root.find(".//geom[@name='camera-stand']") is not None:
            self.built_scenes["workcell"] = sha256(out.encode()).hexdigest()
        return out
