"""Reopen the alternate harness, check surface fit and calculate its one-build electrical limits."""

import csv
from hashlib import sha256
import importlib.util
import json
from math import cos, pi, sqrt
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory

import bpy
import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
STAND = HERE.parent / "stand-umbilical"
sys.path.insert(0, str(STAND))
import layout
from cable_check import clamp_distance
from wiring import wire_schedule

spec = importlib.util.spec_from_file_location(
    "installed", HERE.parent / "dry-workstation/verify.py"
)
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)
from index_check import tree


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def actual_opening(parts):
    # Re-express the triangulated purchased solids in their STEP coordinates;
    # the movable clamp setting is already present in the saved native file.
    matrix = np.linalg.inv(layout.connector_matrix("hood"))
    names = [
        "Lower casting",
        "Upper casting",
        "Unused entry clamp",
        "Cable clamp",
        "Parked clamp screw A",
        "Parked clamp screw B",
        "Cable clamp screw A",
        "Cable clamp screw B",
        "4-40 jack screw R",
        "4-40 jack screw L",
        "Opposite entry cover",
        "Housing screw R",
        "Housing screw L",
    ]
    radii = {}
    with TemporaryDirectory() as scratch:
        directory = Path(scratch)
        for i, n in enumerate(names):
            part = parts["Stand lead | " + n]
            local = part["v"] @ matrix[:3, :3].T + matrix[:3, 3]
            faces = local[part["f"]]
            dtype = np.dtype(
                [
                    ("normal", "<f4", 3),
                    ("vertices", "<f4", (3, 3)),
                    ("attribute", "<u2"),
                ]
            )
            rows = np.zeros(len(faces), dtype=dtype)
            rows["vertices"] = faces
            (directory / f"hood-{i:02}.stl").write_bytes(
                b"\0" * 80 + struct.pack("<I", len(rows)) + rows.tobytes()
            )
            r = clamp_distance(directory, i, 0.0)
            if r < 1000:
                radii[n] = r
    return radii


def crossings(parts):
    added = [p for p in parts if p["name"].startswith("3M trial")]
    other = [p for p in parts if not p["name"].startswith("3M trial")]
    result = {}
    for a in added:
        linked = []
        for b in other:
            if np.any(a["lo"] > b["hi"] + 0.001) or np.any(b["lo"] > a["hi"] + 0.001):
                continue
            if tree(a).overlap(tree(b)):
                linked.append(b["name"])
        result[a["name"]] = sorted(linked)
    return result


def saved_geometry():
    file = OUT / "3M-stand-trial.blend"
    assert Path(bpy.data.filepath).resolve() == file
    fitted_sha = digest(
        HERE.parent / "loader-cover/review/Covered-field-workstation.blend"
    )
    assert (
        fitted_sha
        == bpy.data.collections["3M 3600B • stand cable alternative"][
            "unchanged_source_sha256"
        ]
    )
    bpy.context.scene.frame_set(1)
    parts = host.gathered()
    named = {p["name"]: p for p in parts}
    raw = named["3M trial | 3600B-50 exposed jacket"]["v"].reshape(241, 72, 3)
    center = raw.mean(axis=1)
    assert np.allclose(
        center, layout.bezier(layout.REST, np.linspace(0, 1, 241))[0], atol=3e-5
    )
    od = 2 * np.linalg.norm(raw - center[:, None], axis=2)
    assert np.max(abs(od - 8.128)) < 0.00005
    opening = actual_opening(named)
    bare_clear = min(opening.values()) - 8.636 / 2
    assert (
        bare_clear > 0.22
        and 0.25 < 5 - opening["Upper casting"] < 0.35
        and 0.4 < 5 - opening["Cable clamp"] < 0.5
    )
    contacts = crossings(parts)
    permitted = {
        "Stand lead | Upper casting",
        "Stand lead | Cable clamp",
        "Axis loom • fixed fan-in",
    }
    assert {c for cc in contacts.values() for c in cc} <= permitted, contacts
    assert contacts["3M trial | jacket inside fan-in"] == [], contacts
    assert contacts["3M trial | hood clamp elastomer sleeve"] == [
        "Stand lead | Cable clamp",
        "Stand lead | Upper casting",
    ]
    poses = np.linspace(0, layout.STROKE, 441)
    radius = min(layout.tightest_radius(layout.controls(s)) for s in poses)
    length_error = max(
        abs(layout.length(layout.controls(s)) - layout.SPAN) for s in poses
    )
    old_floor = layout.OD / 2 * cos(pi / 36)
    assert (
        old_floor > 8.636 / 2
        and radius - 8.636 / 2 > layout.MIN_BEND
        and length_error < 1e-4
    )
    hood_piece = named["3M trial | hood clamp elastomer sleeve"]
    # This compact new region stays inside the removable hood throughout the service pull.
    # Check the swept rectangular envelope against all non-connector host AABBs.
    candidates = {}
    for p in parts:
        if p["name"].startswith(("3M trial |", "Stand lead |")):
            continue
        if not np.any(hood_piece["lo"] > p["hi"]) and not np.any(
            p["lo"] > hood_piece["hi"] + [0, 22, 0]
        ):
            triangles = p["v"][p["f"]]
            # The guided EXT's right-hand path is fixed or retracts into its
            # original line. Its left hairpin can translate <=16 mm. Expand
            # every triangle by 16 mm in all three axes to cover both cases.
            motion = 16 if p["name"] == "EXT LAPP 0031322 · jacket" else 0
            lower = triangles.min(1) - motion
            upper = triangles.max(1) + motion
            gap = np.maximum(
                0,
                np.maximum(
                    hood_piece["lo"] - upper, lower - (hood_piece["hi"] + [0, 22, 0])
                ),
            )
            candidates[p["name"]] = float(np.linalg.norm(gap, axis=1).min())
    assert all(d > 0 for d in candidates.values()), candidates
    return dict(
        trial_sha256=digest(file),
        parent_sha256=fitted_sha,
        visible_triangle_instances=len(parts),
        free_jacket_OD_reopened_mm=[float(od.min()), float(od.max())],
        working_sleeve_mm=[10, 8.128, 16],
        jacket_supplier_OD_limits_mm=[7.62, 8.636],
        hood_axis_to_actual_material_first_16mm=opening,
        clearance_at_max_OD_to_closest_rigid_surface_mm=bare_clear,
        sleeve_nominal_radial_compressions_mm={
            n: 5 - r for n, r in opening.items() if r < 5
        },
        surface_crossings_with_retained_solids=contacts,
        swept_internal_sleeve_gap_to_box_candidates_mm=candidates,
        retained_stroke_mm=layout.STROKE,
        analytic_curvature_extrema_per_pose=True,
        pose_step_mm=0.05,
        poses=len(poses),
        minimum_centerline_radius_sampled_mm=radius,
        minimum_largest_jacket_inside_radius_sampled_mm=radius - 8.636 / 2,
        published_general_workmanship_optimum_radius_mm=10 * 8.636,
        earlier_stand_design_floor_mm=layout.MIN_BEND,
        max_length_change_mm=length_error,
        free_jacket_radial_subset_margin_to_original_facets_mm=old_floor - 8.636 / 2,
    )


def schedule():
    # 3M TS-0388 rev D, page 1, table 2. Within each physical pair the background and band swap.
    pairs = (
        "black/red black/white black/green black/blue black/yellow black/brown black/orange "
        "red/white red/green red/blue red/yellow red/brown red/orange green/white green/blue "
        "green/yellow green/brown green/orange white/blue white/yellow white/brown white/orange "
        "blue/yellow blue/brown blue/orange"
    ).split()
    wires = wire_schedule()
    with (STAND / "review/pin-to-pair.csv").open() as f:
        baseline = list(csv.reader(f))[1:]
    assert [tuple(map(str, r)) for r in wires] == [tuple(r) for r in baseline]
    assigned = set()
    with (OUT / "3M-pin-to-pair.csv").open("w", newline="") as f:
        out = csv.writer(f)
        out.writerow(
            [
                "3M physical pair",
                "3M core",
                "3M solid/band",
                "NorComp cup",
                "Destination",
            ]
        )
        for i, (pair, old, pin, net) in enumerate(wires):
            c = pairs[pair - 1]
            if i % 2:
                c = "/".join(reversed(c.split("/")))
            assert c not in assigned
            assigned.add(c)
            out.writerow([pair, i + 1, c, pin, net])
    assert len(assigned) == 50 and sum(bool(r[2]) for r in wires) == 44


def electrical():
    baseline = json.loads((STAND / "review/cable-check.json").read_text())
    power = json.loads(
        (
            HERE.parents[1] / "electronics/axis-power/review/verification.json"
        ).read_text()
    )
    limits = power["operating_points"]["nominal_eFuse_current_A"]
    hk = limits["LOG12"]
    vm = limits["VM_FUSE"]
    ret = hk + vm
    paths = {}
    for name, br in baseline["paths"].items():
        length = br["length_with_allowance_m"]
        # Commissioning acceptance for each wire; 3M gives the strand construction but no max DCR.
        wire = 0.245 * (1 + 0.00393 * (60 - 20)) * length
        r = wire + 0.010
        paths[name] = dict(
            length_m=length,
            wire_ohm_60C=wire,
            with_HD44_ohm=r,
            cap_pF=60.7 * length,
            propagation_ns=5.54 * length,
        )
        if name.startswith("Focus limits"):
            paths[name]["EOL_extra_loop_ohm"] = 2 * r
        else:
            paths[name].update(
                HK_drop_V=(hk + ret) * r,
                VM_drop_V=(vm + ret) * r,
                VM_drop_15pct_current_sensitivity_V=1.15 * (vm + ret) * r,
                power_wiring_loss_W=(vm * vm + hk * hk + ret * ret) * wire,
            )
    longest = max(v["length_m"] for v in paths.values())
    cut_ft = int(np.ceil(longest / 0.3048))
    delay = 2 * longest * 5.54
    assert cut_ft == 3 and delay / 240 < 0.03
    drop = max(p.get("VM_drop_15pct_current_sensitivity_V", 0) for p in paths.values())
    assert 10.8 - drop > 9.3
    # The independent Mueller reference derates 0.08 mm² to 18% at 60 simultaneous cores at 20°C.
    # Apply elementary constant-resistance thermal-headroom scaling to a 70°C working ceiling.
    model = 3.8 * 0.18 * sqrt((70.0 - 40.0) / (70.0 - 20.0))
    assert model > 0.5 > 1.15 * ret
    return dict(
        estimated_cut_m=longest,
        continuous_purchase_ft=cut_ft,
        purchase_cost_INR=cut_ft * 1050.95,
        reserve_m=cut_ft * 0.3048 - longest,
        physical_pairs=25,
        landed_cores=44,
        isolated_spares=6,
        purchasing_sku="19-3600B/50100SF-DS-ND",
        accepted_DCR_max_ohm_m_20C=0.245,
        copper_hot_sensitivity_C=60,
        contact_ohm_per_wire=0.010,
        nominal_VM_A=vm,
        nominal_HK_A=hk,
        maximum_nominal_shared_return_A=ret,
        worst_return_A_at_plus_15pct=1.15 * ret,
        thermal_screen_only_at_40C_A=model,
        product_ampacity_published=False,
        delivered_VM_V_at_10_8V_field_cup_plus_15pct_current=10.8 - drop,
        driver_gate_V=9.3,
        port_terminations_ohm=[120, 120],
        cable_balanced_ohm=91,
        ideal_120ohm_far_reflection=(120 - 91) / (120 + 91),
        one_way_max_ns=delay / 2,
        round_trip_delay_fraction_240ns_min_edge=delay / 240,
        baud=115200,
        paths=paths,
    )


schedule()
report = dict(
    schema="triact.stand-cable-purchase-study/1",
    geometry=saved_geometry(),
    electrical=electrical(),
    physical_qualification=False,
    loaded_bend_or_cycle_life_tested=False,
)
(OUT / "study.json").write_text(json.dumps(report, indent=2) + "\n")
print("Checked saved sleeve, sheath, pair map and electrical screen.")
