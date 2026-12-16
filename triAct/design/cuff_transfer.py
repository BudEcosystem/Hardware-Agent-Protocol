"""Select a stock cuff or size its compliant bore for a surveyed cylindrical control."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
RECEIVERS = ("small", "fine", "coarse")


def number(x):
    return type(x) in (int, float) and math.isfinite(x) and x > 0


def radial_fit(nominal_od, peaks, relief_od, print_error):
    # Grip and relief come from the existing 180-sided sleeve section in pod.grip_cuff.
    crest = nominal_od / 2 - 0.25
    valley = nominal_od / 2 + 0.46
    low, high = peaks
    return {
        "minimum_crest_interference_mm": low / 2 - (crest + print_error),
        "maximum_crest_interference_mm": high / 2
        - (crest * math.cos(math.pi / 180) - print_error),
        "minimum_valley_clearance_mm": valley * math.cos(math.pi / 180)
        - print_error
        - relief_od / 2,
    }


def select(profile, stock_od):
    for name in ("gauge_id", "stand", "control"):
        if not isinstance(profile.get(name), str) or not profile[name].strip():
            raise ValueError("Identify the gauge, stand and control.")
    if profile.get("source") not in ("measured", "dimensional fixture"):
        raise ValueError("Identify the dimensional evidence source.")
    if profile.get("receiver") not in RECEIVERS:
        raise ValueError("Select the installed small, fine or coarse receiver.")
    u = profile.get("diameter_uncertainty_mm")
    print_error = profile.get("radial_print_error_mm")
    alignment = profile.get("radial_alignment_error_mm")
    depth = profile.get("minimum_available_depth_mm")
    rings = profile.get("peak_diameter_bounds_mm")
    full_od = profile.get("max_peak_diameter_across_engagement_mm")
    if not all(number(n) for n in (u, print_error, alignment, depth)) or depth < 11.70:
        raise ValueError(
            "Supply positive uncertainties and at least 11.70 mm usable axial depth."
        )
    if (
        not isinstance(rings, list)
        or len(rings) != 4
        or not all(
            isinstance(r, list) and len(r) == 2 and all(map(number, r)) and r[0] <= r[1]
            for r in rings
        )
    ):
        raise ValueError(
            "Supply ordered peak-diameter bounds at the four grip stations."
        )
    if not number(full_od) or full_od < max(r[1] for r in rings):
        raise ValueError("Survey the maximum peak diameter over the entire engagement length.")
    peaks = [min(r[0] for r in rings) - u, max(r[1] for r in rings) + u]
    margin = print_error + alignment
    if peaks[0] <= 0.5 + 2 * margin:
        raise ValueError("The surveyed bore falls outside the sleeve profile.")
    for name, diameter in (("stock", stock_od), ("resized", sum(peaks) / 2)):
        if diameter > stock_od:
            continue
        fit = radial_fit(diameter, peaks, full_od + u, margin)
        if min(fit.values()) > 1e-5:
            return dict(
                selection=name,
                design_peak_od_mm=diameter,
                host_peak_bounds_mm=peaks,
                **fit,
            )
    raise ValueError(
        "This receiver cannot preserve crest contact, valley clearance and its existing wall envelope."
    )


def section_check(tree, profile):
    from cuff_fit import STATIONS, radial_surface
    from mathutils import Vector

    # One-degree increments include every vertex and face midpoint of each
    # circular 180-sided inner ring. Read these directly from the free mesh.
    directions = [
        Vector((math.cos(math.radians(a)), math.sin(math.radians(a)), 0))
        for a in range(360)
    ]
    margin = profile["radial_print_error_mm"] + profile["radial_alignment_error_mm"]
    u = profile["diameter_uncertainty_mm"]
    bands = profile["peak_diameter_bounds_mm"]
    stations = []
    for z, (low, high) in zip(STATIONS, bands):
        r = [radial_surface(tree, z, d) for d in directions]
        interference = ((low - u) / 2 - max(r) - margin, (high + u) / 2 - min(r) + margin)
        if interference[0] <= 1e-5:
            raise ValueError(f"No guaranteed grip at mesh station {z} mm.")
        stations.append(dict(axial_mm=z, crest_interference_mm=interference))
    largest = (profile["max_peak_diameter_across_engagement_mm"] + u) / 2
    valleys = []
    for z in (0.84, 3.40, 5.72, 8.05, 11.50):
        clearance = min(radial_surface(tree, z, d) for d in directions) - largest - margin
        if clearance <= 1e-5:
            raise ValueError(f"No radial relief at mesh station {z} mm.")
        valleys.append(dict(axial_mm=z, minimum_clearance_mm=clearance))
    return dict(directions_per_station=len(directions), ribs=stations, reliefs=valleys)


def main(profile_path, output, slicer):
    import bpy

    sys.path.insert(0, str(HERE))
    from cuff_fit import cuff_shapes
    from export_fit_kit import export_part, slice_check
    from pod import Group, grip_cuff

    source = Path(bpy.data.filepath)
    profile = json.loads(profile_path.read_bytes())
    receiver = profile.get("receiver")
    if receiver not in RECEIVERS:
        raise ValueError("Select the installed small, fine or coarse receiver.")
    stock = bpy.data.objects[f"{receiver} • ribbed cuff"]
    body = bpy.data.objects[f"{receiver} • integral keyed cup"]
    (collection,) = (c for c in stock.users_collection if body.name in c.all_objects)
    od = float(stock["reference_host_od_mm"])
    fit = select(profile, od)
    cuff = stock
    if fit["selection"] == "resized":
        # The source cuff's second outer station is the unkeyed seat minus 0.07 mm.
        outer = stock.data.shape_keys.key_blocks["Free cuff"].data
        radii = [math.hypot(p.co.x, p.co.y) for p in outer if abs(p.co.z - 0.62) < 1e-5]
        if not radii or max(radii) - min(radii) > 1e-4:
            raise ValueError(
                "The source cup no longer has the expected circular register."
            )
        cuff = grip_cuff(
            Group(bpy.context.scene.collection, "Transfer"),
            receiver,
            sum(radii) / len(radii) + 0.07,
            fit["design_peak_od_mm"] / 2,
            stock.data.materials[0],
        )
    free, _, interface = cuff_shapes(collection, receiver, cuff)
    sections = section_check(free, profile)
    with TemporaryDirectory(dir=output.parent) as temp:
        path = Path(temp) / (receiver + "-cuff.stl")
        scene = bpy.data.scenes.new("Surveyed cuff print")
        bpy.context.window.scene = scene
        stl = export_part(cuff, scene, path)
        proof = dict(
            source_blend=source.name,
            source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            profile=profile,
            stock_peak_od_mm=od,
            fit=fit,
            mesh_sections=sections,
            interface=interface,
            stl=stl,
            toolpath=slice_check(slicer, path, stl["height_mm"]),
        )
        finished = Path(temp) / "fit-package.zip"
        with ZipFile(finished, "x", ZIP_DEFLATED) as archive:
            archive.write(path, path.name)
            archive.writestr("fit.json", json.dumps(proof, indent=2) + "\n")
        os.link(finished, output)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("profile", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--slicer", default="prusa-slicer")
    args = p.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    main(args.profile, args.out, args.slicer)
