#!/usr/bin/env python3
"""
TendoBrick v1.3.1 — Trimesh Watertightness, Print-Bed & PETG Spool Mass Auditor
================================================================================
Audits EVERY exported `.stl` under `/home/bud/Desktop/bud/hms/universal_arm/cad/out/stl/`:
  - Verifies `mesh.is_watertight == True`
  - Verifies `mesh.is_winding_consistent == True`
  - Verifies `mesh.volume > 0`
  - Verifies bounding box fits inside standard `220 x 220 x 250 mm` FDM printer bed
  - Computes exact printed PETG mass per part at `1.27 g/cm^3` x `35%` effective wall+gyroid fill
  - Accounts for canonical build quantities (4x P1 cradle, 4x P1 drum, 5x ATC cam rack bay)
  - Verifies net & gross (+15% scrap/brim/support) printed PETG fits cleanly inside 1x 1,000 g spool!
  - Writes full structured audit report to:
    `/home/bud/Desktop/bud/hms/universal_arm/cad/out/stl_verification_report.json`

Run with:
    /home/bud/Desktop/bud/hms/universal_arm/.venv/bin/python \
        /home/bud/Desktop/bud/hms/universal_arm/cad/verify_stls_trimesh.py
"""

import json
import sys
from pathlib import Path

import numpy as np
import trimesh

ROOT_DIR = Path("/home/bud/Desktop/bud/hms/universal_arm")
SPEC_PATH = ROOT_DIR / "spec" / "architecture.json"
STL_DIR = ROOT_DIR / "cad" / "out" / "stl"
REPORT_PATH = ROOT_DIR / "cad" / "out" / "stl_verification_report.json"

PETG_DENSITY_G_CM3 = 1.27
EFFECTIVE_FILL_FACTOR = 0.35
EFFECTIVE_DENSITY_G_CM3 = PETG_DENSITY_G_CM3 * EFFECTIVE_FILL_FACTOR  # 0.4445 g/cm^3
SCRAP_ALLOWANCE_FACTOR = 1.15  # +15% brim/skirt/support allowance per spec
SPOOL_CAPACITY_G = 1000.0
PRINTER_BED_MM = (220.0, 220.0, 250.0)

# Canonical 6-DOF Universal Desktop Arm build quantities (per architecture.json)
# Note: 15_p5_kdock_blank_tool_plate.stl is exported as a standalone ₹55 DIY blank plate
# (T1..T5 STLs each include their own integral passive K-DOCK base plate, so canonical qty = 1 extra DIY blank).
BUILD_QUANTITIES = {
    "01_base_pedestal_turret_housing.stl": 1,
    "02_j1_carousel_deck.stl": 1,
    "03_j2_shoulder_towers_and_p6_saddle.stl": 1,
    "04_p1_muscle_pod_cradle_and_pillow.stl": 4,
    "05_p1_capstan_drum_two_zone.stl": 4,
    "06_p3_j2_condyle_sector_pulley.stl": 1,
    "07_p4_link_bone_L1_175mm.stl": 1,
    "08_p3_j3_elbow_condyle_pulley.stl": 1,
    "09_p4_link_bone_L2_175mm.stl": 1,
    "10_p2_tsa_booster_housing.stl": 1,
    "11_p3_j4_j5_diff_wrist_housing.stl": 1,
    "12_p4_l3_j6_bay_frame.stl": 1,
    "13_p4_l3_j6_capstan_drum.stl": 1,
    "14_p5_kdock_master_flange.stl": 1,
    "15_p5_kdock_blank_tool_plate.stl": 1,
    "16_t1_soft_gripper_trigger.stl": 1,
    "17_t2_compliant_rotary_driver.stl": 1,
    "18_t3_tactile_force_stylus.stl": 1,
    "19_t4_universal_wrench_clamp.stl": 1,
    "20_t5_fluid_syringe_suction.stl": 1,
    "21_atc_5bay_cam_rack_module.stl": 5,
    "22_p6_controller_enclosure_and_clips.stl": 1,
}


def fits_printer_bed(extents_mm, bed_mm=PRINTER_BED_MM):
    """Checks whether part fits on the 220x220x250 mm bed (allowing 90-deg XY rotation)."""
    dx, dy, dz = [float(v) for v in extents_mm]
    bx, by, bz = bed_mm
    return (dz <= bz) and ((dx <= bx and dy <= by) or (dy <= bx and dx <= by))


def main():
    with open(SPEC_PATH, "r", encoding="utf-8") as f:
        spec = json.load(f)
    spec_petg_net = float(spec["physics_params"]["printed_petg_mass_budget_g"]["total_net_printed_petg_g"])
    spec_petg_gross = float(spec["physics_params"]["printed_petg_mass_budget_g"]["total_gross_printed_petg_g"])

    stl_files = sorted(STL_DIR.glob("*.stl"))
    if not stl_files:
        print(f"ERROR: No STL files found in {STL_DIR}", file=sys.stderr)
        sys.exit(1)

    parts_report = []
    all_passed = True
    total_net_mass_g = 0.0
    total_canonical_without_spare_blank_g = 0.0
    total_volume_cm3_with_qty = 0.0

    print("\n" + "=" * 124)
    print(f"TendoBrick v1.3.1 Trimesh STL Audit ({len(stl_files)} files) | PETG {PETG_DENSITY_G_CM3} g/cm3 x {int(EFFECTIVE_FILL_FACTOR*100)}% fill = {EFFECTIVE_DENSITY_G_CM3:.4f} g/cm3")
    print("=" * 124)
    header = f"{'STL File':<42s} {'Qty':>3s} {'WT':>4s} {'Wind':>4s} {'Bed':>4s} {'BBox (mm)':<24s} {'Vol(cm3)':>8s} {'1x(g)':>7s} {'Tot(g)':>7s} {'Tris':>6s}"
    print(header)
    print("-" * 124)

    for stl_path in stl_files:
        mesh = trimesh.load_mesh(stl_path, force="mesh")
        name = stl_path.name
        qty = BUILD_QUANTITIES.get(name, 1)

        is_wt = bool(mesh.is_watertight)
        is_wind = bool(mesh.is_winding_consistent)
        vol_mm3 = float(mesh.volume)
        vol_cm3 = vol_mm3 / 1000.0
        extents = [round(float(x), 2) for x in mesh.extents]
        bed_ok = fits_printer_bed(extents)
        vol_ok = vol_mm3 > 0.0
        part_ok = is_wt and is_wind and vol_ok and bed_ok

        unit_mass_g = vol_cm3 * EFFECTIVE_DENSITY_G_CM3
        tot_mass_g = unit_mass_g * qty
        total_net_mass_g += tot_mass_g
        if name != "15_p5_kdock_blank_tool_plate.stl":
            total_canonical_without_spare_blank_g += tot_mass_g
        total_volume_cm3_with_qty += vol_cm3 * qty

        if not part_ok:
            all_passed = False

        bbox_str = f"{extents[0]:5.1f}x{extents[1]:5.1f}x{extents[2]:5.1f}"
        print(
            f"{name:<42s} {qty:>3d} {'PASS' if is_wt else 'FAIL':>4s} "
            f"{'PASS' if is_wind else 'FAIL':>4s} {'PASS' if bed_ok else 'FAIL':>4s} "
            f"{bbox_str:<24s} {vol_cm3:>8.2f} {unit_mass_g:>7.2f} {tot_mass_g:>7.2f} {len(mesh.faces):>6d}"
        )

        parts_report.append({
            "file": name,
            "path": str(stl_path),
            "build_qty": qty,
            "is_watertight": is_wt,
            "is_winding_consistent": is_wind,
            "volume_mm3": round(vol_mm3, 2),
            "volume_cm3": round(vol_cm3, 3),
            "bounding_box_mm": {
                "x": extents[0],
                "y": extents[1],
                "z": extents[2],
            },
            "fits_220x220x250_bed": bed_ok,
            "triangles": int(len(mesh.faces)),
            "vertices": int(len(mesh.vertices)),
            "unit_petg_mass_g": round(unit_mass_g, 2),
            "total_petg_mass_g": round(tot_mass_g, 2),
            "passed": part_ok,
        })

    gross_mass_g = total_net_mass_g * SCRAP_ALLOWANCE_FACTOR
    gross_canonical_g = total_canonical_without_spare_blank_g * SCRAP_ALLOWANCE_FACTOR
    spool_ok = gross_mass_g <= SPOOL_CAPACITY_G
    if not spool_ok:
        all_passed = False

    print("-" * 124)
    print(f"Total distinct STL files audited : {len(stl_files)} (minimum required: 16)")
    print(f"Total net PETG (all {len(stl_files)} STLs x qty) : {total_net_mass_g:.2f} g  (canonical excl. extra DIY blank: {total_canonical_without_spare_blank_g:.2f} g; spec budget: {spec_petg_net:.0f} g)")
    print(f"Total gross PETG (+15% scrap/brim): {gross_mass_g:.2f} g  (canonical: {gross_canonical_g:.2f} g; spec budget: {spec_petg_gross:.0f} g)")
    print(f"Single 1,000 g PETG spool margin  : {SPOOL_CAPACITY_G - gross_mass_g:+.2f} g  [{'PASS' if spool_ok else 'FAIL'}]")
    print(f"OVERALL STL AUDIT STATUS          : {'ALL CHECKS PASSED' if all_passed else 'FAILED'}")
    print("=" * 124 + "\n")

    report = {
        "standard": spec["standard"]["short_id"],
        "version": spec["standard"]["version"],
        "stl_directory": str(STL_DIR),
        "stl_count": len(stl_files),
        "assumptions": {
            "petg_solid_density_g_per_cm3": PETG_DENSITY_G_CM3,
            "effective_wall_plus_gyroid_fill_factor": EFFECTIVE_FILL_FACTOR,
            "effective_printed_density_g_per_cm3": round(EFFECTIVE_DENSITY_G_CM3, 4),
            "scrap_brim_support_factor": SCRAP_ALLOWANCE_FACTOR,
            "printer_bed_mm": list(PRINTER_BED_MM),
            "spool_capacity_g": SPOOL_CAPACITY_G,
        },
        "summary": {
            "all_watertight": all(p["is_watertight"] for p in parts_report),
            "all_winding_consistent": all(p["is_winding_consistent"] for p in parts_report),
            "all_positive_volume": all(p["volume_mm3"] > 0 for p in parts_report),
            "all_fit_printer_bed": all(p["fits_220x220x250_bed"] for p in parts_report),
            "total_volume_cm3_with_qty": round(total_volume_cm3_with_qty, 2),
            "total_net_petg_mass_g": round(total_net_mass_g, 2),
            "total_net_petg_mass_canonical_excl_extra_blank_g": round(total_canonical_without_spare_blank_g, 2),
            "total_gross_petg_mass_with_15pct_scrap_g": round(gross_mass_g, 2),
            "spec_budget_net_g": spec_petg_net,
            "spec_budget_gross_g": spec_petg_gross,
            "fits_single_1kg_spool": spool_ok,
            "remaining_spool_margin_g": round(SPOOL_CAPACITY_G - gross_mass_g, 2),
            "overall_pass": all_passed,
        },
        "parts": parts_report,
    }

    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"Saved JSON audit report to: {REPORT_PATH}")

    if not all_passed:
        sys.exit(1)


if __name__ == "__main__":
    main()
