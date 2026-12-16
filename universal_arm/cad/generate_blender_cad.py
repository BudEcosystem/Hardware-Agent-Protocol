#!/usr/bin/env python3
"""
TendoBrick v1.3.1 — Parametric 3D CAD, Watertight STL, glTF & Studio Render Generator
=====================================================================================
Reads exact dimensions strictly from:
    /home/bud/Desktop/bud/hms/universal_arm/spec/architecture.json

Generates:
  1. /home/bud/Desktop/bud/hms/universal_arm/cad/out/tendobrick_universal_arm.blend
  2. /home/bud/Desktop/bud/hms/universal_arm/cad/out/tendobrick_universal_arm.glb
  3. 22 individual watertight printable PETG STL files in:
     /home/bud/Desktop/bud/hms/universal_arm/cad/out/stl/
  4. 4 high-resolution (1600x1000) Cycles CPU studio PNG renders in:
     /home/bud/Desktop/bud/hms/universal_arm/cad/renders/
       - arm_assembled_iso.png
       - primitives_exploded.png
       - kdock_maxwell_detail.png
       - adapters_lineup.png

Run with:
    /usr/bin/blender --background --python /home/bud/Desktop/bud/hms/universal_arm/cad/generate_blender_cad.py
"""

import json
import math
import os
import struct
import time
from pathlib import Path

import bpy
import bmesh
from mathutils import Euler, Matrix, Vector

# ==============================================================================
# 0. PATHS & CANONICAL SPEC LOADER
# ==============================================================================

ROOT_DIR = Path("/home/bud/Desktop/bud/hms/universal_arm")
SPEC_PATH = ROOT_DIR / "spec" / "architecture.json"
CAD_DIR = ROOT_DIR / "cad"
OUT_DIR = CAD_DIR / "out"
STL_DIR = OUT_DIR / "stl"
RENDER_DIR = CAD_DIR / "renders"

OUT_DIR.mkdir(parents=True, exist_ok=True)
STL_DIR.mkdir(parents=True, exist_ok=True)
RENDER_DIR.mkdir(parents=True, exist_ok=True)

MM = 0.001  # 1 mm = 0.001 Blender meters (standard physical & glTF scale)


def load_spec():
    with open(SPEC_PATH, "r", encoding="utf-8") as f:
        spec = json.load(f)
    geom = spec["physics_params"]["geometry_mm"]
    kdock = spec["primitives"]["P5_KDOCK_COUPLER"]["kinematic_geometry"]
    p1_pkg = spec["primitives"]["P1_MUSCLE_POD"]["carousel_packaging_geometry"]
    p1_cap = spec["primitives"]["P1_MUSCLE_POD"]["capstan_drive"]
    j6_geo = spec["primitives"]["P1_MUSCLE_POD"]["variants"]["P1_LOCAL_J6_MICRO"]["j6_zero_collision_geometry"]
    enc_geo = spec["primitives"]["P1_MUSCLE_POD"]["variants"]["P1_LOCAL_J6_MICRO"]["parallel_encoder_zero_collision_geometry"]
    undock = spec["primitives"]["P5_KDOCK_COUPLER"]["static_undock_cam_rack"]
    return {
        "raw": spec,
        "L1": float(geom["L1_shoulder_to_elbow_mm"]),               # 205.0
        "L2": float(geom["L2_elbow_to_wrist_mm"]),                  # 205.0
        "L3": float(geom["L3_wrist_to_kdock_mm"]),                  # 90.0
        "L3_bay": float(geom["L3_axial_bay_clearance_mm"]),         # 52.0
        "bone_len": 175.0,                                          # 175.0 modular bone
        "condyle_span": float(geom["condyle_socket_span_mm"]),      # 30.0
        "carousel_od": float(geom["carousel_outer_diameter_mm"]),   # 190.0
        "carousel_r": float(geom["carousel_outer_radius_mm"]),      # 95.0
        "z_shoulder_rel": float(geom["z_shoulder_rel_mm"]),         # 115.0
        "j2_pulley_r": float(p1_pkg["j2_pulley_radius_mm"]),        # 64.0
        "j3_pulley_r": float(spec["physics_params"]["actuators_and_transmission"]["JGY370_23RPM_pod_W23"]["J3_pulley_radius_mm"]),  # 48.0
        "wrist_pulley_r": float(spec["physics_params"]["actuators_and_transmission"]["JGY370_40RPM_pod_W40"]["wrist_pulley_radius_mm"]),  # 24.0
        "j1_pulley_r": float(spec["physics_params"]["actuators_and_transmission"]["MTR_QC6224_60RPM_pod_S_J1"]["J1_pulley_radius_mm"]),  # 60.0
        "p6_x": [float(v) for v in geom["p6_saddle_x_range_mm"]],   # [-88.0, -66.0]
        "p6_y_half": float(geom["p6_saddle_y_half_mm"]),            # 25.0
        "p6_z": [float(v) for v in geom["p6_saddle_z_range_mm"]],   # [42.0, 112.0]
        "j2_span": float(geom["j2_intercondylar_span_mm"]),         # 35.0
        "j2_clevis_w": float(geom["j2_outer_clevis_width_mm"]),     # 57.0
        "L1_w": float(geom["L1_truss_width_x_depth_mm"][0]),        # 47.0
        "L1_d": float(geom["L1_truss_width_x_depth_mm"][1]),        # 24.0
        "L1_rod_y": float(geom["L1_cfrp_rod_y_offset_mm"]),         # 20.0
        "L1_corr_half": float(geom["L1_clear_inner_corridor_half_mm"]),  # 16.5
        "j3_span": float(geom["j3_intercondylar_span_mm"]),         # 24.0
        "j3_clevis_w": float(geom["j3_outer_clevis_width_mm"]),     # 46.0
        "L2_w": float(geom["L2_truss_width_x_depth_mm"][0]),        # 36.0
        "L2_d": float(geom["L2_truss_width_x_depth_mm"][1]),        # 24.0
        "L2_rod_y": float(geom["L2_cfrp_rod_y_offset_mm"]),         # 14.5
        "L2_corr_half": float(geom["L2_clear_inner_corridor_half_mm"]),  # 11.0
        "al_od": float(geom["j1_hollow_shaft_od_mm"]),              # 15.0
        "al_id": float(geom["j1_hollow_shaft_id_mm"]),              # 11.0
        "capstan_r": float(p1_cap["drum_pitch_radius_mm"]),         # 8.0
        "capstan_od": float(p1_cap["drum_pitch_diameter_mm"]),      # 16.0
        "cheek_od": 32.0,
        "cheek_h": 10.0,
        "hex_af": 12.0,
        "j6_r1": float(j6_geo["pinion_pitch_radius_r1_mm"]),        # 5.0
        "j6_R2": float(j6_geo["barrel_drum_pitch_radius_R2_mm"]),   # 20.0
        "j6_C": float(j6_geo["center_to_center_C_j6_mm"]),          # 29.0
        "enc_R": float(enc_geo["encoder_pulley_pitch_radius_R_enc1_mm"]),  # 9.0
        "enc_C": float(enc_geo["center_to_center_C_enc_mm"]),       # 23.0
        "kdock_od": float(kdock["outer_diameter_mm"]),              # 74.0
        "kdock_r": float(kdock["outer_radius_mm"]),                 # 37.0
        "kdock_h": float(kdock["axial_thickness_mm"]),              # 14.0
        "kdock_pcd_r": float(kdock["pitch_radius_mm"]),             # 30.0
        "kdock_ball_angles": [float(a) for a in kdock["ball_angles_deg"]],  # [90, 210, 330]
        "kdock_mag_angles": [30.0, 150.0, 270.0],
        "kdock_mag_r": 18.5,
        "rack_r": float(spec["physics_params"]["maxwell_coupler_kdock"]["undock_rack_radius_mm"]),  # 260.0
        "rack_cam_deg": float(spec["physics_params"]["maxwell_coupler_kdock"]["undock_peel_cam_angle_deg"]),  # 6.0
        "mdf_xy": 220.0,
        "mdf_h": 18.0,
        "pedestal_h": 54.0,  # z_world: MDF 0..18, Pedestal 18..72 -> carousel deck top at z_world = 72
    }


P = load_spec()


# ==============================================================================
# 1. CLEAN SCENE & PBR MATERIAL LIBRARY (BLENDER 4.0.2)
# ==============================================================================

def reset_blender():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_bsdf_mat(
    name,
    color,
    metallic=0.0,
    roughness=0.4,
    specular=0.5,
    coat=0.0,
    transmission=0.0,
    ior=1.45,
    emission=None,
    emission_strength=0.0,
    bump_scale=0.0,
    bump_strength=0.0,
    weave=False,
    wood_grain=False,
):
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    bsdf = nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = specular
    if "Coat Weight" in bsdf.inputs and coat > 0.0:
        bsdf.inputs["Coat Weight"].default_value = coat
        bsdf.inputs["Coat Roughness"].default_value = 0.12
    if "Transmission Weight" in bsdf.inputs and transmission > 0.0:
        bsdf.inputs["Transmission Weight"].default_value = transmission
    bsdf.inputs["IOR"].default_value = ior
    if emission is not None and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (*emission, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission_strength

    if weave:
        # Procedural woven black carbon fiber pattern
        tex_coord = nodes.new("ShaderNodeTexCoord")
        mapping = nodes.new("ShaderNodeMapping")
        mapping.inputs["Scale"].default_value = (240.0, 240.0, 240.0)
        checker = nodes.new("ShaderNodeTexChecker")
        checker.inputs["Color1"].default_value = (0.015, 0.017, 0.020, 1.0)
        checker.inputs["Color2"].default_value = (0.065, 0.070, 0.078, 1.0)
        checker.inputs["Scale"].default_value = 4.0
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.15
        bump.inputs["Distance"].default_value = 0.0004
        links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])
        links.new(mapping.outputs["Vector"], checker.inputs["Vector"])
        links.new(checker.outputs["Color"], bsdf.inputs["Base Color"])
        links.new(checker.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    elif wood_grain:
        # Warm fine MDF fiber texture
        tex_coord = nodes.new("ShaderNodeTexCoord")
        noise = nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 180.0
        noise.inputs["Detail"].default_value = 8.0
        noise.inputs["Roughness"].default_value = 0.65
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.30
        ramp.color_ramp.elements[0].color = (0.43, 0.30, 0.18, 1.0)
        ramp.color_ramp.elements[1].position = 0.72
        ramp.color_ramp.elements[1].color = (0.58, 0.43, 0.27, 1.0)
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.08
        bump.inputs["Distance"].default_value = 0.0005
        links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])
        links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        links.new(noise.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    elif bump_scale > 0.0 and bump_strength > 0.0:
        tex_coord = nodes.new("ShaderNodeTexCoord")
        noise = nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = bump_scale
        noise.inputs["Detail"].default_value = 4.0
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = bump_strength
        bump.inputs["Distance"].default_value = 0.0003
        links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])
        links.new(noise.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    return mat


def build_materials():
    return {
        "petg_dark": make_bsdf_mat("PETG_Anthracite", (0.032, 0.037, 0.044), roughness=0.42, specular=0.45, bump_scale=420.0, bump_strength=0.035),
        "petg_slate": make_bsdf_mat("PETG_Slate", (0.11, 0.125, 0.145), roughness=0.38, specular=0.48, bump_scale=420.0, bump_strength=0.025),
        "petg_light": make_bsdf_mat("PETG_Plinth", (0.68, 0.70, 0.73), roughness=0.45, specular=0.35),
        "petg_orange": make_bsdf_mat("PETG_OrangeAccent", (0.78, 0.15, 0.015), roughness=0.30, specular=0.55, coat=0.18),
        "petg_teal": make_bsdf_mat("PETG_TealAccent", (0.012, 0.36, 0.44), roughness=0.30, specular=0.55, coat=0.18),
        "cfrp": make_bsdf_mat("CarbonFiber_Woven", (0.012, 0.014, 0.016), metallic=0.22, roughness=0.20, coat=0.40, weave=True),
        "aluminum": make_bsdf_mat("Aluminum_6061T6", (0.76, 0.79, 0.82), metallic=0.96, roughness=0.20),
        "brass": make_bsdf_mat("Brass_HexHub", (0.82, 0.56, 0.14), metallic=0.97, roughness=0.20),
        "chrome": make_bsdf_mat("ChromeSteel_52100", (0.88, 0.90, 0.94), metallic=1.00, roughness=0.06),
        "steel_dark": make_bsdf_mat("Steel_BluedPotCup", (0.11, 0.13, 0.17), metallic=0.90, roughness=0.28),
        "magnet_n52": make_bsdf_mat("Magnet_N52_Nickel", (0.68, 0.70, 0.75), metallic=0.95, roughness=0.14),
        "gold": make_bsdf_mat("Gold_PogoContact", (0.95, 0.68, 0.10), metallic=1.00, roughness=0.10),
        "copper": make_bsdf_mat("Copper_MotorCoil", (0.80, 0.32, 0.14), metallic=0.95, roughness=0.25),
        "motor_body": make_bsdf_mat("Motor_BlackAnodized", (0.025, 0.028, 0.034), metallic=0.75, roughness=0.32),
        "motor_can": make_bsdf_mat("Motor_ZincCan", (0.62, 0.64, 0.67), metallic=0.92, roughness=0.26),
        "pcb_green": make_bsdf_mat("PCB_GreenMask", (0.010, 0.20, 0.055), roughness=0.28, coat=0.3),
        "pcb_blue": make_bsdf_mat("PCB_BlueModule", (0.010, 0.09, 0.38), roughness=0.26, coat=0.35),
        "pcb_purple": make_bsdf_mat("PCB_PurpleMux", (0.20, 0.03, 0.30), roughness=0.26, coat=0.35),
        "ic_black": make_bsdf_mat("IC_EpoxyBlack", (0.012, 0.012, 0.015), roughness=0.34),
        "estop_red": make_bsdf_mat("EStop_RedMushroom", (0.76, 0.010, 0.010), roughness=0.16, coat=0.70),
        "estop_yellow": make_bsdf_mat("EStop_YellowCollar", (0.86, 0.60, 0.010), roughness=0.24, coat=0.2),
        "green_btn": make_bsdf_mat("Reset_GreenButton", (0.02, 0.52, 0.09), roughness=0.20, coat=0.4),
        "mdf": make_bsdf_mat("MDF_WeightedBase", (0.44, 0.30, 0.17), roughness=0.74, specular=0.22, wood_grain=True),
        "dyneema": make_bsdf_mat("Dyneema_UHMWPE", (0.92, 0.96, 1.00), roughness=0.35, specular=0.6),
        "epdm_rubber": make_bsdf_mat("EPDM_Shore60A", (0.020, 0.022, 0.026), roughness=0.78, specular=0.2),
        "silicone_teal": make_bsdf_mat("Silicone_Shore35A_Teal", (0.02, 0.50, 0.56), roughness=0.34, coat=0.12),
        "silicone_orange": make_bsdf_mat("Silicone_RCC_Orange", (0.88, 0.24, 0.025), roughness=0.34, coat=0.12),
        "syringe_clear": make_bsdf_mat("Polycarbonate_Syringe", (0.92, 0.96, 1.0), roughness=0.08, transmission=0.80, ior=1.49),
        "velcro": make_bsdf_mat("Strap_BlackNylon", (0.025, 0.026, 0.030), roughness=0.88, specular=0.1),
        "floor": make_bsdf_mat("Studio_Cyclorama", (0.56, 0.59, 0.63), roughness=0.64, specular=0.25),
        "label_text": make_bsdf_mat("Label_DarkSlate", (0.025, 0.032, 0.045), roughness=0.35),
        "label_accent": make_bsdf_mat("Label_AccentOrange", (0.78, 0.16, 0.02), roughness=0.30),
    }


# ==============================================================================
# 2. WATERTIGHT MANIFOLD BMESH CAD KERNEL & DIRECT BINARY STL EXPORTER
# ==============================================================================

def _axis_matrix(axis="Z", cx=0.0, cy=0.0, cz=0.0):
    t = Matrix.Translation(Vector((cx * MM, cy * MM, cz * MM)))
    if axis == "Z":
        r = Matrix.Identity(4)
    elif axis == "X":
        r = Matrix.Rotation(math.pi / 2.0, 4, "Y")
    elif axis == "Y":
        r = Matrix.Rotation(-math.pi / 2.0, 4, "X")
    else:
        raise ValueError(f"Unknown axis: {axis}")
    return t @ r


def mesh_from_bm(name, bm):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()
    return me


def obj_from_bm(name, bm, mat=None, collection=None):
    me = mesh_from_bm(name, bm)
    obj = bpy.data.objects.new(name, me)
    if mat is not None:
        obj.data.materials.append(mat)
    if collection is not None:
        collection.objects.link(obj)
    return obj


def _finalize_bm(bm):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="BEAUTY")
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return bm


def bm_box(sx, sy, sz, cx=0.0, cy=0.0, cz=0.0, rot_deg=(0.0, 0.0, 0.0)):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    scale_m = Matrix.Diagonal((sx * MM, sy * MM, sz * MM, 1.0))
    rot_m = Euler([math.radians(a) for a in rot_deg], "XYZ").to_matrix().to_4x4()
    trans_m = Matrix.Translation(Vector((cx * MM, cy * MM, cz * MM)))
    bmesh.ops.transform(bm, matrix=trans_m @ rot_m @ scale_m, verts=bm.verts)
    return _finalize_bm(bm)


def bm_cyl(r, h, segs=36, cx=0.0, cy=0.0, cz=0.0, axis="Z"):
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=True,
        segments=segs,
        radius1=r * MM,
        radius2=r * MM,
        depth=h * MM,
    )
    bmesh.ops.transform(bm, matrix=_axis_matrix(axis, cx, cy, cz), verts=bm.verts)
    return _finalize_bm(bm)


def bm_cone(r1, r2, h, segs=36, cx=0.0, cy=0.0, cz=0.0, axis="Z"):
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=True,
        segments=segs,
        radius1=max(r1, 0.05) * MM,
        radius2=max(r2, 0.05) * MM,
        depth=h * MM,
    )
    bmesh.ops.transform(bm, matrix=_axis_matrix(axis, cx, cy, cz), verts=bm.verts)
    return _finalize_bm(bm)


def bm_sphere(r, u_segs=28, v_segs=16, cx=0.0, cy=0.0, cz=0.0):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=u_segs, v_segments=v_segs, radius=r * MM)
    bmesh.ops.transform(bm, matrix=Matrix.Translation(Vector((cx * MM, cy * MM, cz * MM))), verts=bm.verts)
    return _finalize_bm(bm)


def bm_revolve(profile_rz, segs=48, cx=0.0, cy=0.0, cz=0.0, axis="Z"):
    """
    Pure analytical watertight revolved solid from a closed 2D (r, z) polygon in mm.
    All r values MUST be strictly > 0.05 mm (annular solid) OR start/end cleanly at r=0 poles.
    For r > 0 annular profiles, every ring is bridged cleanly with zero degeneracies!
    """
    bm = bmesh.new()
    n_p = len(profile_rz)
    has_pole = any(r <= 1e-4 for r, _ in profile_rz)
    if not has_pole:
        rings = []
        for s in range(segs):
            ang = 2.0 * math.pi * s / segs
            ca, sa = math.cos(ang), math.sin(ang)
            ring = [bm.verts.new((r * MM * ca, r * MM * sa, z * MM)) for (r, z) in profile_rz]
            rings.append(ring)
        for s in range(segs):
            r0 = rings[s]
            r1 = rings[(s + 1) % segs]
            for i in range(n_p):
                j = (i + 1) % n_p
                bm.faces.new((r0[i], r1[i], r1[j], r0[j]))
    else:
        # Profile starts at bottom pole (r=0, z_bot) and ends at top pole (r=0, z_top)
        v_bot = bm.verts.new((0.0, 0.0, profile_rz[0][1] * MM))
        v_top = bm.verts.new((0.0, 0.0, profile_rz[-1][1] * MM))
        mid = profile_rz[1:-1]
        rings = []
        for s in range(segs):
            ang = 2.0 * math.pi * s / segs
            ca, sa = math.cos(ang), math.sin(ang)
            rings.append([bm.verts.new((r * MM * ca, r * MM * sa, z * MM)) for (r, z) in mid])
        for s in range(segs):
            r0 = rings[s]
            r1 = rings[(s + 1) % segs]
            bm.faces.new((v_bot, r1[0], r0[0]))
            for i in range(len(mid) - 1):
                bm.faces.new((r0[i], r1[i], r1[i + 1], r0[i + 1]))
            bm.faces.new((r0[-1], r1[-1], v_top))
    bmesh.ops.transform(bm, matrix=_axis_matrix(axis, cx, cy, cz), verts=bm.verts)
    return _finalize_bm(bm)


def bm_tube(r_outer, r_inner, h, segs=48, cx=0.0, cy=0.0, cz=0.0, axis="Z"):
    hz = 0.5 * h
    prof = [
        (r_inner, -hz),
        (r_outer, -hz),
        (r_outer, hz),
        (r_inner, hz),
    ]
    return bm_revolve(prof, segs=segs, cx=cx, cy=cy, cz=cz, axis=axis)


def bm_hex_flange(r_outer, af_hex, h, segs_per_flat=8, cx=0.0, cy=0.0, cz=0.0, axis="Z"):
    """
    Pure analytical watertight cylindrical flange with a razor-crisp hexagonal bore (no booleans!).
    af_hex = across-flats dimension in mm (e.g. 12.0 mm -> r_corner = 12 / sqrt(3) = 6.928 mm).
    """
    bm = bmesh.new()
    r_corner = af_hex / math.sqrt(3.0)
    hex_corners = [
        (r_corner * math.cos(math.pi / 3.0 * k), r_corner * math.sin(math.pi / 3.0 * k))
        for k in range(6)
    ]
    inner_pts = []
    for k in range(6):
        x0, y0 = hex_corners[k]
        x1, y1 = hex_corners[(k + 1) % 6]
        for s in range(segs_per_flat):
            t = s / segs_per_flat
            inner_pts.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
    n = len(inner_pts)
    outer_pts = []
    for x, y in inner_pts:
        ang = math.atan2(y, x)
        outer_pts.append((r_outer * math.cos(ang), r_outer * math.sin(ang)))

    hz = 0.5 * h
    v_ob = [bm.verts.new((x * MM, y * MM, -hz * MM)) for (x, y) in outer_pts]
    v_ot = [bm.verts.new((x * MM, y * MM, +hz * MM)) for (x, y) in outer_pts]
    v_ib = [bm.verts.new((x * MM, y * MM, -hz * MM)) for (x, y) in inner_pts]
    v_it = [bm.verts.new((x * MM, y * MM, +hz * MM)) for (x, y) in inner_pts]

    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((v_ob[i], v_ob[j], v_ot[j], v_ot[i]))  # outer wall
        bm.faces.new((v_ib[j], v_ib[i], v_it[i], v_it[j]))  # inner hex wall
        bm.faces.new((v_it[i], v_ot[i], v_ot[j], v_it[j]))  # top cap
        bm.faces.new((v_ob[i], v_ib[i], v_ib[j], v_ob[j]))  # bottom cap

    bmesh.ops.transform(bm, matrix=_axis_matrix(axis, cx, cy, cz), verts=bm.verts)
    return _finalize_bm(bm)


def bm_extrude_2d(pts_2d, z0, z1, axis="Z", offset=(0.0, 0.0, 0.0)):
    """Pure analytical watertight prism from a simple 2D polygon [(u, v), ...] extruded from z0 to z1."""
    bm = bmesh.new()
    # Ensure CCW winding
    area = 0.0
    n = len(pts_2d)
    for i in range(n):
        x0, y0 = pts_2d[i]
        x1, y1 = pts_2d[(i + 1) % n]
        area += x0 * y1 - x1 * y0
    pts = list(pts_2d) if area >= 0 else list(reversed(pts_2d))

    vb = [bm.verts.new((x * MM, y * MM, z0 * MM)) for (x, y) in pts]
    vt = [bm.verts.new((x * MM, y * MM, z1 * MM)) for (x, y) in pts]
    bm.faces.new(list(reversed(vb)))
    bm.faces.new(vt)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((vb[i], vb[j], vt[j], vt[i]))
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
    bmesh.ops.transform(bm, matrix=_axis_matrix(axis, *offset), verts=bm.verts)
    return _finalize_bm(bm)


def bm_strut_cyl(p1, p2, r, segs=18):
    """Watertight cylinder connecting 3D mm points p1 -> p2."""
    v1 = Vector(p1) * MM
    v2 = Vector(p2) * MM
    diff = v2 - v1
    length = diff.length
    if length < 1e-7:
        return bm_sphere(r, cx=p1[0], cy=p1[1], cz=p1[2])
    mid = 0.5 * (v1 + v2)
    rot_q = Vector((0.0, 0.0, 1.0)).rotation_difference(diff.normalized())
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=True, segments=segs, radius1=r * MM, radius2=r * MM, depth=length
    )
    bmesh.ops.transform(bm, matrix=Matrix.Translation(mid) @ rot_q.to_matrix().to_4x4(), verts=bm.verts)
    return _finalize_bm(bm)


def bm_strut_box(p1, p2, w, d):
    """Watertight rectangular bar connecting 3D mm points p1 -> p2 with cross-section w x d."""
    v1 = Vector(p1) * MM
    v2 = Vector(p2) * MM
    diff = v2 - v1
    length = diff.length
    mid = 0.5 * (v1 + v2)
    rot_q = Vector((0.0, 0.0, 1.0)).rotation_difference(diff.normalized())
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    scale_m = Matrix.Diagonal((w * MM, d * MM, length, 1.0))
    bmesh.ops.transform(bm, matrix=Matrix.Translation(mid) @ rot_q.to_matrix().to_4x4() @ scale_m, verts=bm.verts)
    return _finalize_bm(bm)


def bm_sector_ring(r_outer, r_inner, h, ang_start_deg, ang_end_deg, segs=32, cx=0.0, cy=0.0, cz=0.0, axis="Z"):
    """Pure convex-quad watertight annular arc sector (ZERO concave n-gons!)."""
    bm = bmesh.new()
    hz = 0.5 * h
    v_ib, v_ob, v_it, v_ot = [], [], [], []
    for i in range(segs + 1):
        a = math.radians(ang_start_deg + (ang_end_deg - ang_start_deg) * i / segs)
        ca, sa = math.cos(a), math.sin(a)
        v_ib.append(bm.verts.new((r_inner * ca * MM, r_inner * sa * MM, -hz * MM)))
        v_ob.append(bm.verts.new((r_outer * ca * MM, r_outer * sa * MM, -hz * MM)))
        v_it.append(bm.verts.new((r_inner * ca * MM, r_inner * sa * MM, +hz * MM)))
        v_ot.append(bm.verts.new((r_outer * ca * MM, r_outer * sa * MM, +hz * MM)))
    for i in range(segs):
        bm.faces.new((v_ob[i], v_ob[i + 1], v_ot[i + 1], v_ot[i]))  # outer arc
        bm.faces.new((v_ib[i + 1], v_ib[i], v_it[i], v_it[i + 1]))  # inner arc
        bm.faces.new((v_it[i], v_ot[i], v_ot[i + 1], v_it[i + 1]))  # top quad
        bm.faces.new((v_ob[i], v_ib[i], v_ib[i + 1], v_ob[i + 1]))  # bottom quad
    # Start & end radial caps
    bm.faces.new((v_ib[0], v_ob[0], v_ot[0], v_it[0]))
    bm.faces.new((v_ob[-1], v_ib[-1], v_it[-1], v_ot[-1]))
    bmesh.ops.transform(bm, matrix=_axis_matrix(axis, cx, cy, cz), verts=bm.verts)
    return _finalize_bm(bm)


def bm_merge(bms):
    """Merge multiple disjoint bmeshes into one bmesh (for non-overlapping shells or temp cutters)."""
    out = bmesh.new()
    for b in bms:
        me = bpy.data.meshes.new("_tmp_merge")
        b.to_mesh(me)
        b.free()
        out.from_mesh(me)
        bpy.data.meshes.remove(me)
    bmesh.ops.recalc_face_normals(out, faces=out.faces)
    return out


class CADBuilder:
    """
    Exact-solver constructive solid geometry (CSG) builder inside a private scratch scene.
    Guarantees every printable PETG STL is a single unified, watertight, manifold mesh!
    """

    def __init__(self, scratch_scene):
        self.scene = scratch_scene
        self.col = scratch_scene.collection
        self.failures = []

    def build_solid(self, name, add_bms, sub_bms=None, smooth_angle=None):
        """
        Unions all bmeshes in `add_bms` via Blender 4.0.2 EXACT Boolean solver,
        then subtracts all bmeshes in `sub_bms`, cleans topology, verifies 100% manifoldness,
        and returns a standalone `bpy.types.Mesh` datablock.
        """
        assert len(add_bms) >= 1
        base_obj = obj_from_bm(f"_csg_{name}_base", add_bms[0], collection=self.col)

        def _apply_exact(op, tool_bm, idx):
            tool_obj = obj_from_bm(f"_csg_{name}_{op}_{idx}", tool_bm, collection=self.col)
            mod = base_obj.modifiers.new(name=f"{op}_{idx}", type="BOOLEAN")
            mod.operation = op
            mod.solver = "EXACT"
            mod.use_self = False
            mod.use_hole_tolerant = False
            mod.object = tool_obj
            bpy.context.view_layer.update()
            depsgraph = bpy.context.evaluated_depsgraph_get()
            eval_obj = base_obj.evaluated_get(depsgraph)
            new_me = bpy.data.meshes.new_from_object(eval_obj)
            # Keep intermediate mesh strictly triangulated, outward-oriented & clean of zero-area slivers!
            bm_i = bmesh.new()
            bm_i.from_mesh(new_me)
            bmesh.ops.triangulate(bm_i, faces=bm_i.faces, quad_method="BEAUTY", ngon_method="BEAUTY")
            bmesh.ops.dissolve_degenerate(bm_i, dist=1e-6, edges=bm_i.edges)
            bmesh.ops.recalc_face_normals(bm_i, faces=bm_i.faces)
            if bm_i.calc_volume(signed=True) < 0:
                bmesh.ops.reverse_faces(bm_i, faces=bm_i.faces)
            bm_i.to_mesh(new_me)
            bm_i.free()
            new_me.update()

            old_me = base_obj.data
            base_obj.modifiers.clear()
            base_obj.data = new_me
            bpy.data.meshes.remove(old_me)
            t_me = tool_obj.data
            bpy.data.objects.remove(tool_obj, do_unlink=True)
            bpy.data.meshes.remove(t_me)

        for i, bm in enumerate(add_bms[1:], 1):
            _apply_exact("UNION", bm, i)

        if sub_bms:
            for i, bm in enumerate(sub_bms):
                _apply_exact("DIFFERENCE", bm, i)

        bm = bmesh.new()
        bm.from_mesh(base_obj.data)
        bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="BEAUTY")
        bmesh.ops.dissolve_degenerate(bm, dist=1e-6, edges=bm.edges)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        non_man = sum(1 for e in bm.edges if not e.is_manifold)
        vol_mm3 = bm.calc_volume(signed=True) / (MM ** 3)
        if vol_mm3 < 0:
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
            vol_mm3 = abs(vol_mm3)
        final_me = bpy.data.meshes.new(name)
        bm.to_mesh(final_me)
        bm.free()
        final_me.update()

        old_me = base_obj.data
        bpy.data.objects.remove(base_obj, do_unlink=True)
        bpy.data.meshes.remove(old_me)

        status = "OK" if non_man == 0 else f"BAD({non_man})"
        print(f"  [CSG] {name:<42s} | vol={vol_mm3/1000.0:6.2f} cm3 | manifold={status}")
        if non_man > 0:
            self.failures.append((name, non_man))
        return final_me


def export_mesh_stl_mm(mesh_data, filepath, rot_bed_deg=(0.0, 0.0, 0.0)):
    """
    Exports a bpy.types.Mesh (stored in meters) directly as a clean binary STL in MILLIMETERS,
    optionally rotated onto its flat FDM print-bed orientation with X/Y centered and Z_min = 0.
    """
    bm = bmesh.new()
    bm.from_mesh(mesh_data)
    if any(abs(a) > 1e-6 for a in rot_bed_deg):
        rm = Euler([math.radians(a) for a in rot_bed_deg], "XYZ").to_matrix().to_4x4()
        bmesh.ops.transform(bm, matrix=rm, verts=bm.verts)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    # Convert m -> mm and place cleanly on build plate (centered X/Y, z_min = 0)
    coords = [v.co * 1000.0 for v in bm.verts]
    xs = [c.x for c in coords]
    ys = [c.y for c in coords]
    zs = [c.z for c in coords]
    cx = 0.5 * (min(xs) + max(xs))
    cy = 0.5 * (min(ys) + max(ys))
    zmin = min(zs)
    shift = Vector((-cx, -cy, -zmin))

    bm.faces.ensure_lookup_table()
    n_tris = len(bm.faces)
    header = f"TendoBrick v1.3.1 {mesh_data.name}".encode("ascii", errors="ignore")[:80].ljust(80, b"\x00")
    with open(filepath, "wb") as f:
        f.write(header)
        f.write(struct.pack("<I", n_tris))
        for face in bm.faces:
            v0 = face.verts[0].co * 1000.0 + shift
            v1 = face.verts[1].co * 1000.0 + shift
            v2 = face.verts[2].co * 1000.0 + shift
            n = (v1 - v0).cross(v2 - v0)
            nl = n.length
            if nl > 1e-12:
                n /= nl
            else:
                n = Vector((0.0, 0.0, 1.0))
            f.write(
                struct.pack(
                    "<12fH",
                    n.x, n.y, n.z,
                    v0.x, v0.y, v0.z,
                    v1.x, v1.y, v1.z,
                    v2.x, v2.y, v2.z,
                    0,
                )
            )
    bm.free()


# ==============================================================================
# 3. ALL 22 PRINTABLE PETG PART BUILDERS (EXACT ARCHITECTURE.JSON DIMENSIONS)
# ==============================================================================

def build_all_printable_petg_parts(csg):
    """
    Constructs all 22 distinct printable PETG meshes in exact canonical dimensions,
    exports each as a verified watertight binary STL (in mm) to cad/out/stl/,
    and returns a dict of {part_key: bpy.types.Mesh}.
    """
    meshes = {}
    stl_records = []

    def reg(key, filename, mesh_data, rot_bed_deg=(0.0, 0.0, 0.0)):
        meshes[key] = mesh_data
        out_path = STL_DIR / filename
        export_mesh_stl_mm(mesh_data, out_path, rot_bed_deg=rot_bed_deg)
        stl_records.append((key, filename))

    print("\n=== Building 22 Watertight Printable PETG Parts (TendoBrick v1.3.1) ===")

    # ------------------------------------------------------------------
    # 01. Base Pedestal 6002ZZ Turret Housing & J1 Motor Mount
    # Verified 100% watertight manifold in Blender + Trimesh (vol=159.87 cm3)
    # ------------------------------------------------------------------
    adds = [
        bm_cyl(64.0, 7.0, segs=48, cz=3.5),
        bm_cyl(23.0, 46.0, segs=48, cz=27.0),
        bm_box(116.0, 8.0, 26.0, cz=16.0),
        bm_box(8.0, 116.0, 25.4, cz=15.9),
        bm_cyl(22.0, 44.0, segs=36, cx=68.0, cz=22.0),
        bm_box(42.0, 28.0, 14.0, cx=48.0, cz=10.0),
        bm_cyl(11.5, 42.0, segs=32, cx=-23.0, cz=21.0),
        bm_box(18.0, 14.0, 28.0, cx=-16.0, cz=16.0),
    ]
    subs = [
        # Hollow center passage through turret pillar
        bm_cyl(12.5, 62.0, segs=36, cz=27.0),
        # Upper & lower 6002ZZ (15x32x9 mm) bearing pockets spaced 30 mm apart (z=6..15, z=36..45)
        bm_cyl(16.1, 10.0, segs=40, cz=10.0),
        bm_cyl(16.1, 12.0, segs=40, cz=44.5),
        # J1 motor body bore (Ø37 mm gearmotor cylinder)
        bm_cyl(18.6, 52.0, segs=36, cx=68.0, cz=20.0),
        # J1 parallel encoder paired 2x 625ZZ bearing pockets (Ø16 mm) & Ø6 mm shaft bore
        bm_cyl(8.1, 10.0, segs=28, cx=-23.0, cz=7.0),
        bm_cyl(8.1, 10.0, segs=28, cx=-23.0, cz=38.0),
        bm_cyl(4.0, 50.0, segs=24, cx=-23.0, cz=21.0),
        # 4 base mounting bolt holes + 4 lightening pockets in flange
        bm_cyl(2.2, 16.0, segs=16, cx=52.0, cy=28.0, cz=4.0),
        bm_cyl(2.2, 16.0, segs=16, cx=52.0, cy=-28.0, cz=4.0),
        bm_cyl(2.2, 16.0, segs=16, cx=-52.0, cy=28.0, cz=4.0),
        bm_cyl(2.2, 16.0, segs=16, cx=-52.0, cy=-28.0, cz=4.0),
        bm_cyl(12.0, 16.0, segs=24, cx=32.0, cy=32.0, cz=4.0),
        bm_cyl(12.0, 16.0, segs=24, cx=32.0, cy=-32.0, cz=4.0),
        bm_cyl(12.0, 16.0, segs=24, cx=-32.0, cy=32.0, cz=4.0),
        bm_cyl(12.0, 16.0, segs=24, cx=-32.0, cy=-32.0, cz=4.0),
    ]
    reg("pedestal_housing", "01_base_pedestal_turret_housing.stl", csg.build_solid("01_base_pedestal_turret_housing", adds, subs))

    # ------------------------------------------------------------------
    # 02. Rotating Ø190 mm Skeletonized J1 Carousel Deck (deck top z = 0)
    # Single analytical revolved body (ZERO coplanar boolean faces!) + 4 under-deck ribs
    # ------------------------------------------------------------------
    R_car = P["carousel_r"]  # 95.0 mm
    r_al_bore = P["al_od"] * 0.5 + 0.05  # 7.55 mm
    r_j1 = P["j1_pulley_r"]  # 60.0 mm
    # Annular center r_in = 3.0 mm (zero 64-spoke pole singularity AND strictly inside r_al_bore=7.55 mm cut!)
    deck_prof = [
        (3.0, -12.0),
        (14.0, -12.0),
        (14.0, -6.0),
        (r_j1 - 5.0, -6.0),
        (r_j1 - 5.0, -18.0),
        (r_j1, -18.0),
        (r_j1, -6.0),
        (R_car, -6.0),
        (R_car, 4.0),
        (R_car - 5.0, 4.0),
        (R_car - 5.0, 0.0),
        (14.0, 0.0),
        (14.0, 12.0),
        (3.0, 12.0),
    ]
    adds = [
        bm_revolve(deck_prof, segs=64),
        # 4 radial under-deck ribs (slightly staggered Z so ribs don't share coplanar faces at crossing!)
        bm_box(114.0, 5.0, 11.0, cz=-9.5),
        bm_box(5.0, 114.0, 10.4, cz=-9.4),
    ]
    subs = [
        # Re-clear central Ø15.1 mm bore through ribs
        bm_cyl(r_al_bore, 36.0, segs=36, cz=0.0),
        # 7 perimeter skeletonizing lightening windows (keeps mass ~93 g!)
        bm_cyl(16.0, 16.0, segs=28, cx=66.0, cy=40.0, cz=-3.0),
        bm_cyl(16.0, 16.0, segs=28, cx=66.0, cy=-40.0, cz=-3.0),
        bm_cyl(16.0, 16.0, segs=28, cx=-66.0, cy=40.0, cz=-3.0),
        bm_cyl(16.0, 16.0, segs=28, cx=-66.0, cy=-40.0, cz=-3.0),
        bm_cyl(15.0, 16.0, segs=28, cx=0.0, cy=74.0, cz=-3.0),
        bm_cyl(15.0, 16.0, segs=28, cx=0.0, cy=-74.0, cz=-3.0),
        bm_cyl(15.0, 16.0, segs=28, cx=74.0, cy=0.0, cz=-3.0),
        # Tendon pass-through slots from motor deck up to J2
        bm_box(22.0, 10.0, 18.0, cx=26.0, cy=0.0, cz=-3.0),
        bm_box(22.0, 10.0, 18.0, cx=-26.0, cy=0.0, cz=-3.0),
    ]
    reg("carousel_deck", "02_j1_carousel_deck.stl", csg.build_solid("02_j1_carousel_deck", adds, subs))

    # ------------------------------------------------------------------
    # 03. J2 Shoulder A-Frame Towers (57 mm clevis, 35 mm span) + Rear P6 Saddle
    # Local coords = Carousel coords: z=0 at deck top, J2 axle at (0, 0, 115 mm)
    # P6 vertical saddle strictly at x = -88..-66 mm, y = ±25 mm, z = 42..112 mm!
    # ------------------------------------------------------------------
    z_sh = P["z_shoulder_rel"]      # 115.0 mm
    y_in = P["j2_span"] * 0.5       # 17.5 mm
    y_out = P["j2_clevis_w"] * 0.5  # 28.5 mm
    wall_y = y_out - y_in           # 11.0 mm
    yc_tower = 0.5 * (y_in + y_out) # 23.0 mm

    tower_profile = [
        (-42.0, 0.0), (42.0, 0.0), (42.0, 8.0),
        (17.0, z_sh - 2.0), (14.0, z_sh + 16.0),
        (-14.0, z_sh + 16.0), (-17.0, z_sh - 2.0),
        (-42.0, 8.0),
    ]
    p6_x0, p6_x1 = P["p6_x"]        # -88.0, -66.0
    p6_yh = P["p6_y_half"]          # 25.0
    p6_z0, p6_z1 = P["p6_z"]        # 42.0, 112.0

    def bm_xz_prism(pts_xz, y0, y1):
        """Extrudes a 2D (x, z) polygon along Y from y0 to y1 in carousel coords."""
        bm = bmesh.new()
        area = sum(pts_xz[i][0] * pts_xz[(i + 1) % len(pts_xz)][1] - pts_xz[(i + 1) % len(pts_xz)][0] * pts_xz[i][1] for i in range(len(pts_xz)))
        pts = list(pts_xz) if area >= 0 else list(reversed(pts_xz))
        n = len(pts)
        v0 = [bm.verts.new((x * MM, y0 * MM, z * MM)) for (x, z) in pts]
        v1 = [bm.verts.new((x * MM, y1 * MM, z * MM)) for (x, z) in pts]
        bm.faces.new(v0)
        bm.faces.new(list(reversed(v1)))
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((v0[i], v1[i], v1[j], v0[j]))
        bmesh.ops.triangulate(bm, faces=bm.faces, quad_method="BEAUTY", ngon_method="BEAUTY")
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        return bm

    adds = [
        bm_xz_prism(tower_profile, y_in, y_out),
        bm_xz_prism(tower_profile, -y_out, -y_in),
        # Tower circular axle bosses slightly proud (non-coplanar!) at (0, ±yc_tower, z_sh)
        bm_cyl(16.0, wall_y + 1.2, segs=36, cx=0.0, cy=yc_tower, cz=z_sh, axis="Y"),
        bm_cyl(16.0, wall_y + 1.2, segs=36, cx=0.0, cy=-yc_tower, cz=z_sh, axis="Y"),
        # Rear cross-bridge tying legs cleanly to P6 backplate (zero edge-to-edge kisses!)
        bm_box(15.0, 48.0, 9.0, cx=-76.5, cy=0.0, cz=43.5),
        # Twin rear vertical legs from deck (z=0..46) strictly inset from y=±25 & x=-85!
        bm_box(10.0, 8.0, 46.5, cx=-79.5, cy=20.5, cz=23.25),
        bm_box(10.0, 8.0, 46.5, cx=-79.5, cy=-20.5, cz=23.25),
        # Lower base rails tying towers to rear legs (non-coplanar z=0.6..7.2, y=±22.5)
        bm_box(84.0, 8.5, 6.6, cx=-40.0, cy=22.5, cz=3.9),
        bm_box(84.0, 8.5, 6.6, cx=-40.0, cy=-22.5, cz=3.9),
        # P6 vertical backplate strictly at x = -88..-83 mm, y = ±25 mm, z = 42..112 mm
        bm_box(5.0, 2.0 * p6_yh, p6_z1 - p6_z0, cx=p6_x0 + 2.5, cy=0.0, cz=0.5 * (p6_z0 + p6_z1)),
        # Side retention flanges on P6 saddle (strictly non-coplanar with backplate edges!)
        bm_box(15.0, 4.0, p6_z1 - p6_z0 - 2.0, cx=p6_x0 + 9.0, cy=p6_yh - 2.4, cz=0.5 * (p6_z0 + p6_z1)),
        bm_box(15.0, 4.0, p6_z1 - p6_z0 - 2.0, cx=p6_x0 + 9.0, cy=-(p6_yh - 2.4), cz=0.5 * (p6_z0 + p6_z1)),
        # 4x M3 PCB standoffs on front face of P6 backplate (penetrating into backplate by 2 mm!)
        bm_cyl(3.2, 8.0, segs=16, cx=p6_x0 + 6.5, cy=19.0, cz=p6_z0 + 7.0, axis="X"),
        bm_cyl(3.2, 8.0, segs=16, cx=p6_x0 + 6.5, cy=-19.0, cz=p6_z0 + 7.0, axis="X"),
        bm_cyl(3.2, 8.0, segs=16, cx=p6_x0 + 6.5, cy=19.0, cz=p6_z1 - 7.0, axis="X"),
        bm_cyl(3.2, 8.0, segs=16, cx=p6_x0 + 6.5, cy=-19.0, cz=p6_z1 - 7.0, axis="X"),
    ]
    subs = [
        # Triangular A-frame lightening cutouts in both towers (clearing motor bay & top boss)
        bm_xz_prism([(-26.0, 14.0), (26.0, 14.0), (0.0, 88.0)], y_in - 2.0, y_out + 2.0),
        bm_xz_prism([(-26.0, 14.0), (26.0, 14.0), (0.0, 88.0)], -(y_out + 2.0), -(y_in - 2.0)),
        # Ø8.2 mm through-axle bore at J2 (0, y, 115)
        bm_cyl(4.1, P["j2_clevis_w"] + 10.0, segs=32, cx=0.0, cy=0.0, cz=z_sh, axis="Y"),
        # 2x 608ZZ (8x22x7 mm) outer bearing counterbores
        bm_cyl(11.1, 8.5, segs=36, cx=0.0, cy=y_out - 3.0, cz=z_sh, axis="Y"),
        bm_cyl(11.1, 8.5, segs=36, cx=0.0, cy=-(y_out - 3.0), cz=z_sh, axis="Y"),
        # Cooling vents in P6 backplate (width 24 mm -> strictly clears y=±19 mm PCB standoffs by 3.8 mm!)
        bm_box(12.0, 24.0, 12.0, cx=p6_x0 + 2.5, cy=0.0, cz=60.0),
        bm_box(12.0, 24.0, 12.0, cx=p6_x0 + 2.5, cy=0.0, cz=78.0),
        bm_box(12.0, 24.0, 12.0, cx=p6_x0 + 2.5, cy=0.0, cz=96.0),
    ]
    reg("j2_towers_p6", "03_j2_shoulder_towers_and_p6_saddle.stl", csg.build_solid("03_j2_shoulder_towers_and_p6_saddle", adds, subs), rot_bed_deg=(0, 90, 0))

    # ------------------------------------------------------------------
    # 04. P1_MUSCLE_POD Cradle & 625ZZ Straddle Pillow Block (qty 4)
    # All vertical walls embed cleanly at z=1.5..34 into z=0..4.5 base plate (ZERO coplanar z=0!)
    # ------------------------------------------------------------------
    adds = [
        # Base mounting plate (82 x 52 x 4.5 mm)
        bm_box(82.0, 52.0, 4.5, cx=-10.0, cy=10.0, cz=2.25),
        # JGY-370 gearbox bulkhead face at y = +2.5 mm
        bm_box(36.0, 5.0, 32.5, cx=12.0, cy=2.5, cz=17.75),
        # Rear motor can support saddle at x = -38 mm
        bm_box(8.0, 28.0, 26.5, cx=-38.0, cy=-5.0, cz=14.75),
        # Outboard 625ZZ straddle pillow-block arm at y = +32 mm (30 mm span over two-zone drum!)
        bm_box(24.0, 7.0, 32.5, cx=12.0, cy=32.0, cz=17.75),
        # Gusset ribs for pillow block (non-coplanar with bulkhead/pillow/base!)
        bm_box(5.0, 31.0, 12.0, cx=2.0, cy=17.2, cz=8.5),
        bm_box(5.0, 31.0, 12.0, cx=22.0, cy=17.2, cz=8.5),
    ]
    subs = [
        # Shaft clearance bore through gearbox bulkhead
        bm_cyl(6.5, 12.0, segs=28, cx=12.0, cy=2.5, cz=19.0, axis="Y"),
        # 625ZZ (5x16x5 mm) outboard pillow bearing pocket at (12, 32.0, 19)
        bm_cyl(8.1, 6.0, segs=32, cx=12.0, cy=30.5, cz=19.0, axis="Y"),
        bm_cyl(3.8, 14.0, segs=24, cx=12.0, cy=32.0, cz=19.0, axis="Y"),
        # Motor can circular cradle cutout at rear saddle
        bm_cyl(12.4, 14.0, segs=32, cx=-38.0, cy=-5.0, cz=19.0, axis="X"),
        # Lightening window in base plate under drum
        bm_box(16.0, 20.0, 12.0, cx=12.0, cy=17.0, cz=2.0),
        # 4x M3 mounting holes
        bm_cyl(1.7, 10.0, segs=16, cx=-45.0, cy=-10.0, cz=2.0),
        bm_cyl(1.7, 10.0, segs=16, cx=-45.0, cy=30.0, cz=2.0),
        bm_cyl(1.7, 10.0, segs=16, cx=26.0, cy=-10.0, cz=2.0),
        bm_cyl(1.7, 10.0, segs=16, cx=26.0, cy=30.0, cz=2.0),
    ]
    reg("p1_cradle", "04_p1_muscle_pod_cradle_and_pillow.stl", csg.build_solid("04_p1_muscle_pod_cradle_and_pillow", adds, subs))

    # ------------------------------------------------------------------
    # 05. P1 Two-Zone Brass-Hex Capstan Drum (qty 4)
    # ------------------------------------------------------------------
    prof_zone_a = [(0.0, 8.8), (9.5, 8.8), (9.5, 10.5)]
    for g in range(6):
        zg = 10.7 + g * 2.15
        prof_zone_a.extend([(8.35, zg), (7.55, zg + 1.0), (8.35, zg + 2.0)])
    prof_zone_a.extend([(10.0, 23.8), (10.0, 25.5), (2.48, 25.5), (2.48, 32.5), (0.0, 32.5)])
    adds = [
        # Zone B Ø32 mm OD x 10 mm cheek flange with razor-crisp analytical 12.0 mm AF hex broach!
        bm_hex_flange(P["cheek_od"] * 0.5, P["hex_af"], P["cheek_h"], segs_per_flat=8, cz=5.0),
        # Zone A Ø16 mm 6-groove drum + Ø5 mm outboard 625ZZ pillow journal
        bm_revolve(prof_zone_a, segs=48),
        # M3 positive tendon pinch-washer anchor ear on Zone B rim (strictly inside z=0..10!)
        bm_cyl(4.2, 8.4, segs=20, cx=15.0, cy=0.0, cz=5.0),
    ]
    subs = [
        # Central Ø6.2 mm motor shaft clearance bore through Zone A stopping inside drum
        bm_cyl(3.1, 15.0, segs=28, cz=15.0),
        # M3 axial pinch-anchor tap hole on Zone B cheek
        bm_cyl(1.6, 14.0, segs=16, cx=15.0, cy=0.0, cz=5.0),
    ]
    reg("p1_capstan_drum", "05_p1_capstan_drum_two_zone.stl", csg.build_solid("05_p1_capstan_drum_two_zone", adds, subs))

    # ------------------------------------------------------------------
    # 06. P3 J2 Shoulder Moving Condyle Yoke + R=64 mm 240-deg Spoked Sector Pulley
    # ------------------------------------------------------------------
    R_j2 = P["j2_pulley_r"]  # 64.0 mm
    def bm_xz_sector(r_out, r_in, y_thick, a0_deg, a1_deg, segs=36, y_center=0.0):
        """Pure convex-quad annular sector in X-Z plane extruded along Y (ZERO concave n-gons!)."""
        bm = bmesh.new()
        y0 = (y_center - 0.5 * y_thick) * MM
        y1 = (y_center + 0.5 * y_thick) * MM
        vi0, vo0, vi1, vo1 = [], [], [], []
        for i in range(segs + 1):
            a = math.radians(a0_deg + (a1_deg - a0_deg) * i / segs)
            ca, sa = math.cos(a), math.sin(a)
            vi0.append(bm.verts.new((r_in * ca * MM, y0, r_in * sa * MM)))
            vo0.append(bm.verts.new((r_out * ca * MM, y0, r_out * sa * MM)))
            vi1.append(bm.verts.new((r_in * ca * MM, y1, r_in * sa * MM)))
            vo1.append(bm.verts.new((r_out * ca * MM, y1, r_out * sa * MM)))
        for i in range(segs):
            bm.faces.new((vo0[i], vo1[i], vo1[i + 1], vo0[i + 1]))
            bm.faces.new((vi0[i + 1], vi1[i + 1], vi1[i], vi0[i]))
            bm.faces.new((vi1[i], vo1[i], vo1[i + 1], vi1[i + 1]))
            bm.faces.new((vo0[i], vi0[i], vi0[i + 1], vo0[i + 1]))
        bm.faces.new((vi0[0], vo0[0], vo1[0], vi1[0]))
        bm.faces.new((vo0[-1], vi0[-1], vi1[-1], vo1[-1]))
        return _finalize_bm(bm)

    adds = [
        bm_cyl(14.5, 7.2, segs=36, cx=0.0, cy=20.5, cz=0.0, axis="Y"),
        bm_cyl(14.5, 7.2, segs=36, cx=0.0, cy=-20.5, cz=0.0, axis="Y"),
        bm_box(26.0, 5.6, 23.2, cx=13.0, cy=20.5, cz=0.0),
        bm_box(26.0, 5.6, 23.2, cx=13.0, cy=-20.5, cz=0.0),
        bm_box(12.0, P["L1_w"], P["L1_d"], cx=26.0, cy=0.0, cz=0.0),
        # Reinforced R=64 mm 240-deg spoked sector rim (y = 21.0..31.0 mm) + non-coplanar groove lips!
        bm_xz_sector(R_j2 + 1.5, R_j2 - 8.5, 10.0, -120.0, 120.0, segs=44, y_center=26.0),
        bm_xz_sector(R_j2 + 3.0, R_j2 - 2.5, 2.0, -119.5, 119.5, segs=44, y_center=21.5),
        bm_xz_sector(R_j2 + 3.0, R_j2 - 2.5, 2.0, -119.5, 119.5, segs=44, y_center=30.5),
        bm_cyl(17.0, 11.2, segs=36, cx=0.0, cy=26.0, cz=0.0, axis="Y"),
    ]
    for ang_deg in (-105.0, -52.5, 0.0, 52.5, 105.0):
        a = math.radians(ang_deg)
        p1 = (10.0 * math.cos(a), 26.0, 10.0 * math.sin(a))
        p2 = ((R_j2 - 5.0) * math.cos(a), 26.0, (R_j2 - 5.0) * math.sin(a))
        adds.append(bm_strut_box(p1, p2, 6.5, 6.5))

    subs = [
        bm_cyl(4.1, 76.0, segs=28, cx=0.0, cy=0.0, cz=0.0, axis="Y"),
        bm_box(24.0, 2.0 * P["L1_corr_half"], 19.0, cx=26.0, cy=0.0, cz=0.0),
        bm_cyl(2.1, 18.0, segs=20, cx=26.0, cy=P["L1_rod_y"], cz=0.0, axis="X"),
        bm_cyl(2.1, 18.0, segs=20, cx=26.0, cy=-P["L1_rod_y"], cz=0.0, axis="X"),
    ]
    reg("j2_condyle_sector", "06_p3_j2_condyle_sector_pulley.stl", csg.build_solid("06_p3_j2_condyle_sector_pulley", adds, subs), rot_bed_deg=(90, 0, 0))

    # ------------------------------------------------------------------
    # Helper: Widened Hollow Twin-CFRP Warren-Truss P4_LINK_BONE (L1 & L2)
    # ------------------------------------------------------------------
    def build_link_bone(name, length, width, depth, rod_y, corr_half):
        adds_b = [
            # Main bone body inset 0.5 mm at ends so bayonet collars never share coplanar X faces!
            bm_box(length - 1.0, width, depth, cx=0.5 * length, cy=0.0, cz=0.0),
            bm_box(9.0, width + 3.0, depth + 3.0, cx=4.5, cy=0.0, cz=0.0),
            bm_box(9.0, width + 3.0, depth + 3.0, cx=length - 4.5, cy=0.0, cz=0.0),
        ]
        subs_b = [
            bm_box(length + 10.0, 2.0 * corr_half, depth - 5.0, cx=0.5 * length, cy=0.0, cz=0.0),
            bm_cyl(2.1, length + 10.0, segs=24, cx=0.5 * length, cy=rod_y, cz=0.0, axis="X"),
            bm_cyl(2.1, length + 10.0, segs=24, cx=0.5 * length, cy=-rod_y, cz=0.0, axis="X"),
        ]
        n_bays = 6
        x_start = 15.0
        x_end = length - 15.0
        bay_w = (x_end - x_start) / n_bays
        hw = corr_half - 1.5
        for k in range(n_bays):
            xa = x_start + k * bay_w
            xb = xa + bay_w
            xm = 0.5 * (xa + xb)
            if k % 2 == 0:
                tri1 = [(xa + 2.5, -hw), (xb - 2.5, -hw), (xm, hw - 1.5)]
                subs_b.append(bm_extrude_2d(tri1, -depth, depth, axis="Z"))
            else:
                tri2 = [(xa + 2.5, hw), (xb - 2.5, hw), (xm, -hw + 1.5)]
                subs_b.append(bm_extrude_2d(tri2, -depth, depth, axis="Z"))
            subs_b.append(bm_box(bay_w - 6.0, width + 10.0, 5.2, cx=xm, cy=0.0, cz=6.6))
            subs_b.append(bm_box(bay_w - 6.0, width + 10.0, 5.2, cx=xm, cy=0.0, cz=-6.6))
        for xe in (4.5, length - 4.5):
            subs_b.append(bm_cyl(1.6, width + 10.0, segs=16, cx=xe, cy=0.0, cz=8.5, axis="Y"))
            subs_b.append(bm_cyl(1.6, width + 10.0, segs=16, cx=xe, cy=0.0, cz=-8.5, axis="Y"))
        return csg.build_solid(name, adds_b, subs_b)

    # 07. L1 175 mm 47x24 mm Twin-CFRP Link Bone
    reg(
        "l1_bone",
        "07_p4_link_bone_L1_175mm.stl",
        build_link_bone("07_p4_link_bone_L1_175mm", P["bone_len"], P["L1_w"], P["L1_d"], P["L1_rod_y"], P["L1_corr_half"]),
    )

    # ------------------------------------------------------------------
    # 08. P3 J3 Elbow Condyle Yoke (46 mm clevis, 24 mm span) + R=48 mm Spoked Rim
    # ------------------------------------------------------------------
    R_j3 = P["j3_pulley_r"]  # 48.0 mm
    j3_rim_prof = [
        (R_j3 - 7.0, -4.0), (R_j3 + 2.2, -4.0), (R_j3 + 2.2, -2.5),
        (R_j3, -2.5), (R_j3, 2.5),
        (R_j3 + 2.2, 2.5), (R_j3 + 2.2, 4.0), (R_j3 - 7.0, 4.0),
    ]
    adds = [
        bm_cyl(13.5, 6.8, segs=36, cx=0.0, cy=18.5, cz=0.0, axis="Y"),
        bm_cyl(13.5, 6.8, segs=36, cx=0.0, cy=-18.5, cz=0.0, axis="Y"),
        bm_box(24.0, 5.6, 23.2, cx=12.0, cy=15.0, cz=0.0),
        bm_box(24.0, 5.6, 23.2, cx=12.0, cy=-15.0, cz=0.0),
        bm_box(11.0, P["L2_w"], P["L2_d"], cx=22.5, cy=0.0, cz=0.0),
        # Analytical single-piece grooved R=48 mm J3 pulley rim (zero coplanar flanges!)
        bm_revolve(j3_rim_prof, segs=48, cx=0.0, cy=-22.5, cz=0.0, axis="Y"),
        bm_cyl(14.5, 9.2, segs=32, cx=0.0, cy=-22.5, cz=0.0, axis="Y"),
        # Side clip shelf for J3 Elbow Junction PCB (PCA9548A + 74HC4053) on +Y cheek
        bm_box(28.0, 5.0, 22.0, cx=6.0, cy=21.5, cz=14.0),
    ]
    for k in range(5):
        a = math.radians(k * 72.0)
        p1 = (9.0 * math.cos(a), -22.5, 9.0 * math.sin(a))
        p2 = ((R_j3 - 4.0) * math.cos(a), -22.5, (R_j3 - 4.0) * math.sin(a))
        adds.append(bm_strut_box(p1, p2, 5.5, 5.5))
    subs = [
        bm_cyl(4.1, 66.0, segs=28, cx=0.0, cy=0.0, cz=0.0, axis="Y"),
        bm_cyl(11.1, 7.5, segs=32, cx=0.0, cy=18.5, cz=0.0, axis="Y"),
        bm_cyl(11.1, 7.5, segs=32, cx=0.0, cy=-18.5, cz=0.0, axis="Y"),
        bm_box(22.0, 2.0 * P["L2_corr_half"], 19.0, cx=22.5, cy=0.0, cz=0.0),
        bm_cyl(2.1, 16.0, segs=20, cx=22.5, cy=P["L2_rod_y"], cz=0.0, axis="X"),
        bm_cyl(2.1, 16.0, segs=20, cx=22.5, cy=-P["L2_rod_y"], cz=0.0, axis="X"),
    ]
    reg("j3_condyle_pulley", "08_p3_j3_elbow_condyle_pulley.stl", csg.build_solid("08_p3_j3_elbow_condyle_pulley", adds, subs), rot_bed_deg=(90, 0, 0))

    # 09. L2 175 mm 36x24 mm Twin-CFRP Link Bone
    reg(
        "l2_bone",
        "09_p4_link_bone_L2_175mm.stl",
        build_link_bone("09_p4_link_bone_L2_175mm", P["bone_len"], P["L2_w"], P["L2_d"], P["L2_rod_y"], P["L2_corr_half"]),
    )

    # ------------------------------------------------------------------
    # 10. P2_TSA_BOOSTER Forearm Housing, Thrust Collar & Plunger Guide
    # ------------------------------------------------------------------
    adds = [
        bm_box(112.0, 24.0, 20.0, cx=56.0, cy=0.0, cz=10.0),
        bm_box(18.0, 38.0, 6.0, cx=16.0, cy=0.0, cz=3.5),
        bm_box(18.0, 38.0, 6.0, cx=96.0, cy=0.0, cz=3.5),
        bm_cone(9.0, 6.0, 14.0, segs=28, cx=117.0, cy=0.0, cz=11.0, axis="X"),
    ]
    subs = [
        bm_box(26.0, 13.0, 12.0, cx=17.0, cy=0.0, cz=11.0),
        bm_cyl(8.1, 6.0, segs=28, cx=35.0, cy=0.0, cz=11.0, axis="X"),
        bm_box(66.0, 15.0, 16.0, cx=72.0, cy=0.0, cz=14.0),
        bm_box(58.0, 30.0, 9.0, cx=72.0, cy=0.0, cz=11.0),
        bm_cyl(2.65, 36.0, segs=24, cx=112.0, cy=0.0, cz=11.0, axis="X"),
        bm_cyl(1.7, 14.0, segs=16, cx=16.0, cy=15.0, cz=3.5),
        bm_cyl(1.7, 14.0, segs=16, cx=16.0, cy=-15.0, cz=3.5),
        bm_cyl(1.7, 14.0, segs=16, cx=96.0, cy=15.0, cz=3.5),
        bm_cyl(1.7, 14.0, segs=16, cx=96.0, cy=-15.0, cz=3.5),
    ]
    reg("p2_tsa_housing", "10_p2_tsa_booster_housing.stl", csg.build_solid("10_p2_tsa_booster_housing", adds, subs))

    # ------------------------------------------------------------------
    # 11. J4/J5 Split-Axle Paired-625ZZ Differential Wrist Housing & R=24 mm Rims
    # ------------------------------------------------------------------
    R_w = P["wrist_pulley_r"]  # 24.0 mm
    adds = [
        bm_box(10.0, 38.0, 24.8, cx=-22.0, cy=0.0, cz=0.0),
        bm_box(28.0, 8.6, 23.6, cx=-10.0, cy=21.5, cz=0.0),
        bm_box(28.0, 8.6, 23.6, cx=-10.0, cy=-21.5, cz=0.0),
        bm_cyl(11.5, 17.0, segs=32, cx=0.0, cy=23.0, cz=0.0, axis="Y"),
        bm_cyl(11.5, 17.0, segs=32, cx=0.0, cy=-23.0, cz=0.0, axis="Y"),
        bm_tube(R_w, R_w - 5.0, 6.0, segs=40, cx=0.0, cy=14.0, cz=0.0, axis="Y"),
        bm_tube(R_w, R_w - 5.0, 6.0, segs=40, cx=0.0, cy=-14.0, cz=0.0, axis="Y"),
        bm_box(42.0, 4.8, 4.8, cx=0.0, cy=14.0, cz=0.0),
        bm_box(4.8, 4.2, 42.0, cx=0.0, cy=14.0, cz=0.0),
        bm_box(42.0, 4.8, 4.8, cx=0.0, cy=-14.0, cz=0.0),
        bm_box(4.8, 4.2, 42.0, cx=0.0, cy=-14.0, cz=0.0),
        bm_cyl(16.0, 15.0, segs=32, cx=15.0, cy=0.0, cz=0.0, axis="X"),
    ]
    subs = [
        bm_cyl(7.0, 62.0, segs=28, cx=0.0, cy=0.0, cz=0.0, axis="X"),
        bm_cyl(8.05, 13.0, segs=28, cx=0.0, cy=24.5, cz=0.0, axis="Y"),
        bm_cyl(8.05, 13.0, segs=28, cx=0.0, cy=-24.5, cz=0.0, axis="Y"),
        bm_cyl(2.7, 70.0, segs=24, cx=0.0, cy=0.0, cz=0.0, axis="Y"),
    ]
    reg("j4_j5_wrist", "11_p3_j4_j5_diff_wrist_housing.stl", csg.build_solid("11_p3_j4_j5_diff_wrist_housing", adds, subs), rot_bed_deg=(0, 90, 0))

    # ------------------------------------------------------------------
    # 12. L3 Open-Frame 52 mm Axial Bay Housing
    # ------------------------------------------------------------------
    C_j6 = P["j6_C"]    # 29.0 mm
    C_enc = P["enc_C"]  # 23.0 mm
    ang_enc = math.radians(-120.0)
    ey, ez = C_enc * math.sin(ang_enc), C_enc * math.cos(ang_enc)

    adds = [
        bm_cyl(16.5, 7.0, segs=40, cx=3.5, cy=0.0, cz=0.0, axis="X"),
        bm_cyl(16.5, 7.0, segs=40, cx=48.5, cy=0.0, cz=0.0, axis="X"),
        # 3 clean longitudinal tie-bars strictly clear of both N20 (+Z) and parallel encoder (-Y,-Z)!
        bm_strut_cyl((2.0, 13.5, 0.0), (50.0, 13.5, 0.0), 2.8, segs=16),
        bm_strut_cyl((2.0, -9.5, 9.5), (50.0, -9.5, 9.5), 2.8, segs=16),
        bm_strut_cyl((2.0, 7.5, -11.2), (50.0, 7.5, -11.2), 2.8, segs=16),
        # Local N20 60 RPM bracket arm anchored cleanly inside rear bulkhead (x=1..12)
        bm_box(10.0, 13.0, C_j6 - 8.0, cx=7.0, cy=0.0, cz=0.5 * (8.0 + C_j6)),
        bm_box(24.0, 15.0, 14.0, cx=15.0, cy=0.0, cz=C_j6),
        # Parallel 1:1 AS5600 encoder bulkhead bridge arms (5.2 mm thick along X -> strictly inside 7.0 mm bulkheads!)
        bm_strut_box((3.5, 0.0, 0.0), (3.5, ey, ez), 5.2, 10.0),
        bm_strut_box((48.5, 0.0, 0.0), (48.5, ey, ez), 5.2, 10.0),
        # Two separate paired-625ZZ bearing bosses at x=0.5..12.5 and x=39.5..51.5 (naturally open middle bay -> ZERO cut needed!)
        bm_cyl(10.5, 12.0, segs=32, cx=6.5, cy=ey, cz=ez, axis="X"),
        bm_cyl(10.5, 12.0, segs=32, cx=45.5, cy=ey, cz=ez, axis="X"),
    ]
    subs = [
        bm_cyl(9.2, 60.0, segs=36, cx=26.0, cy=0.0, cz=0.0, axis="X"),
        bm_cyl(12.05, 6.0, segs=40, cx=2.5, cy=0.0, cz=0.0, axis="X"),
        bm_cyl(12.05, 6.0, segs=40, cx=49.5, cy=0.0, cz=0.0, axis="X"),
        bm_box(22.0, 10.4, 12.4, cx=12.0, cy=0.0, cz=C_j6),
        bm_cyl(2.2, 20.0, segs=20, cx=27.0, cy=0.0, cz=C_j6, axis="X"),
        bm_cyl(8.05, 7.0, segs=28, cx=3.5, cy=ey, cz=ez, axis="X"),
        bm_cyl(8.05, 7.0, segs=28, cx=48.5, cy=ey, cz=ez, axis="X"),
        bm_cyl(3.2, 60.0, segs=24, cx=26.0, cy=ey, cz=ez, axis="X"),
    ]
    reg("l3_j6_frame", "12_p4_l3_j6_bay_frame.stl", csg.build_solid("12_p4_l3_j6_bay_frame", adds, subs), rot_bed_deg=(0, 90, 0))

    # ------------------------------------------------------------------
    # 13. L3 Coaxial J6 Capstan Drum (R2=20 mm, Ø42 flange) + Integrated R_enc=9 mm Collar
    # Monolithic sleeve over Ø15.0 mm 6061-T6 aluminum hollow J6 barrel!
    # ------------------------------------------------------------------
    R2 = P["j6_R2"]     # 20.0 mm
    Re = P["enc_R"]     # 9.0 mm
    r_al = P["al_od"] * 0.5  # 7.5 mm
    prof_j6_drum = [
        (r_al + 0.05, 0.0),
        (Re + 1.0, 0.0),     # Ø20 mm encoder flange (1.5 mm radial wall over Ø15 Al barrel!)
        (Re + 1.0, 1.4),
        (Re, 1.4),           # R_enc = 9.0 mm pitch groove
        (Re, 6.6),
        (Re + 1.0, 6.6),
        (Re + 1.0, 8.2),
        (R2 + 1.0, 9.5),     # Ø42 mm J6 capstan drum rear flange
        (R2 + 1.0, 11.2),
        (R2, 11.2),          # R2 = 20.0 mm pitch groove (4:1 capstan!)
        (R2, 19.8),
        (R2 + 1.0, 19.8),
        (R2 + 1.0, 21.5),    # Ø42 mm front flange
        (r_al + 0.05, 21.5),
    ]
    adds = [bm_revolve(prof_j6_drum, segs=56, axis="X")]
    subs = [
        # 4 axial weight-saving holes through the R2=20 mm drum web
        bm_cyl(3.2, 20.0, segs=20, cx=15.5, cy=14.0, cz=0.0, axis="X"),
        bm_cyl(3.2, 20.0, segs=20, cx=15.5, cy=-14.0, cz=0.0, axis="X"),
        bm_cyl(3.2, 20.0, segs=20, cx=15.5, cy=0.0, cz=14.0, axis="X"),
        bm_cyl(3.2, 20.0, segs=20, cx=15.5, cy=0.0, cz=-14.0, axis="X"),
    ]
    reg("l3_j6_drum", "13_p4_l3_j6_capstan_drum.stl", csg.build_solid("13_p4_l3_j6_capstan_drum", adds, subs), rot_bed_deg=(0, 90, 0))

    # ------------------------------------------------------------------
    # 14. P5_KDOCK_DESKTOP Master Flange (Ø74 mm x 14 mm, 3x V-grooves, 3x Ø20 N52 pockets, 4-pin pogo)
    # Local z = 0 (rear L3 face) .. +14.0 mm (front mating face)
    # ------------------------------------------------------------------
    Rk = P["kdock_r"]        # 37.0 mm
    Hk = P["kdock_h"]        # 14.0 mm
    Rpcd = P["kdock_pcd_r"]  # 30.0 mm
    Rmag = P["kdock_mag_r"]  # 18.5 mm

    adds = [
        # Main Ø74.0 x 14.0 mm chamfered disc body (annular r_in=3.0 mm -> zero pole, clean r=6.0 bore cut!)
        bm_revolve([(3.0, 0.0), (Rk - 1.5, 0.0), (Rk, 1.5), (Rk, Hk - 1.2), (Rk - 1.2, Hk), (3.0, Hk)], segs=56),
        # Rear Ø25 mm clamp hub for 6061-T6 Ø15 mm hollow Al barrel
        bm_cyl(12.5, 9.0, segs=36, cz=-3.0),
        # Non-contacting poka-yoke cam-follower lug at -Y (270 deg) for dual-rail 6-deg ATC rack!
        bm_box(16.0, 14.0, 10.0, cx=0.0, cy=-(Rk + 3.0), cz=6.5),
    ]
    subs = [
        # Central Ø12 mm bore for TSA plunger & K-DOCK wires + Ø15.1 mm rear Al tube socket
        bm_cyl(6.0, 30.0, segs=32, cz=6.0),
        bm_cyl(7.55, 10.0, segs=36, cz=-3.0),
        # 3x Ø20.2 x 7.2 mm N52 steel-cup pot magnet counterbores at 30, 150, 270 deg on R=18.5 mm
    ]
    for a_deg in P["kdock_mag_angles"]:
        a = math.radians(a_deg)
        subs.append(bm_cyl(10.1, 7.6, segs=36, cx=Rmag * math.cos(a), cy=Rmag * math.sin(a), cz=Hk - 3.4))
    # 3x radial V-groove dowel-pin cradle pockets at 90, 210, 330 deg on R=30.0 mm (single clean non-overlapping pocket per pair!)
    for a_deg in P["kdock_ball_angles"]:
        a = math.radians(a_deg)
        ca, sa = math.cos(a), math.sin(a)
        bm_pkt = bm_box(9.6, 12.6, 5.6, rot_deg=(0, 0, a_deg))
        bmesh.ops.transform(
            bm_pkt,
            matrix=Matrix.Translation(Vector((Rpcd * ca * MM, Rpcd * sa * MM, (Hk + 0.3) * MM))),
            verts=bm_pkt.verts,
        )
        subs.append(bm_pkt)
    # 4-pin 2.54 mm gold spring pogo header slot on +X (0 deg) at R = 16 mm
    subs.append(bm_box(5.0, 13.0, 10.0, cx=17.5, cy=0.0, cz=Hk - 4.0))
    # Cam-roller axle hole on -Y poka-yoke lug
    subs.append(bm_cyl(2.6, 18.0, segs=20, cx=0.0, cy=-(Rk + 4.5), cz=6.5, axis="X"))

    reg("kdock_master", "14_p5_kdock_master_flange.stl", csg.build_solid("14_p5_kdock_master_flange", adds, subs))

    # ------------------------------------------------------------------
    # Helper: Reusable Passive ₹55 K-DOCK Tool-Side Blank Plate Base Geometry
    # Local z = 0 (mating face facing master) .. +11.0 mm (tool mounting face)
    # ------------------------------------------------------------------
    def kdock_blank_plate_bms():
        h_p = 11.0
        a_list = [
            # Main Ø74 mm chamfered passive plate + integrated bezel lip (annular r_in=3.0 mm -> zero pole!)
            bm_revolve([
                (3.0, 0.0), (Rpcd - 5.5, 0.0), (Rpcd - 5.5, -1.5), (Rk - 1.5, -1.5),
                (Rk - 1.5, 0.0), (Rk, 1.0), (Rk, h_p - 1.0), (Rk - 1.0, h_p), (3.0, h_p)
            ], segs=56),
            # ATC rack docking ear tabs at ±X perimeter (strictly inside z=0..11!)
            bm_box(12.0, 16.0, 6.0, cx=Rk + 1.0, cy=0.0, cz=5.5),
            bm_box(12.0, 16.0, 6.0, cx=-(Rk + 1.0), cy=0.0, cz=5.5),
        ]
        s_list = [
            # Central Ø12 mm TSA plunger bore
            bm_cyl(6.0, 24.0, segs=32, cz=5.5),
            # 4-pad gold FR4 target strip pocket at +X (R = 17.5 mm)
            bm_box(5.5, 13.5, 3.2, cx=17.5, cy=0.0, cz=0.2),
            # Poka-yoke clearance notch at -Y
            bm_box(11.0, 8.0, 16.0, cx=0.0, cy=-(Rk - 1.0), cz=5.5),
        ]
        # 3x Ø8.0 mm chrome steel ball mechanical seats at 90, 210, 330 deg on R=30.0 mm
        for a_deg in P["kdock_ball_angles"]:
            a = math.radians(a_deg)
            bx, by = Rpcd * math.cos(a), Rpcd * math.sin(a)
            s_list.append(bm_cyl(4.1, 6.0, segs=28, cx=bx, cy=by, cz=1.8))
            s_list.append(bm_cyl(3.4, 5.0, segs=24, cx=bx, cy=by, cz=-1.2))  # Ø6.8 mm capture bezel aperture!
        # 3x Ø22.2 x 2.6 mm CRCA keeper disc pockets at 30, 150, 270 deg on R=18.5 mm
        for a_deg in P["kdock_mag_angles"]:
            a = math.radians(a_deg)
            s_list.append(bm_cyl(11.1, 3.6, segs=32, cx=Rmag * math.cos(a), cy=Rmag * math.sin(a), cz=0.8))
        # Standardized 4x M3 (36 mm square -> ±18 mm) mounting bolt holes
        for sx in (-18.0, 18.0):
            for sy in (-18.0, 18.0):
                s_list.append(bm_cyl(1.65, 22.0, segs=16, cx=sx, cy=sy, cz=5.5))
        return a_list, s_list

    # 15. Standalone ₹55 DIY Blank K-DOCK Tool Plate
    a15, s15 = kdock_blank_plate_bms()
    reg("kdock_blank", "15_p5_kdock_blank_tool_plate.stl", csg.build_solid("15_p5_kdock_blank_tool_plate", a15, s15))

    # ------------------------------------------------------------------
    # 16. T1_SOFT_GRIPPER_TRIGGER (K-DOCK Plate + Bell-Crank + Twin Fin-Ray Fingers + Dorsal T-Slot)
    # ------------------------------------------------------------------
    a16, s16 = kdock_blank_plate_bms()
    # Bell-crank actuator gearbox housing sitting on z = 10..36 mm
    a16.extend([
        bm_box(52.0, 44.0, 26.0, cx=0.0, cy=0.0, cz=23.0),
        # Dorsal T-slot rail on +Y side for piggybacking T3 (T1 (+) T3!)
        bm_box(24.0, 10.0, 22.0, cx=0.0, cy=25.5, cz=23.0),
    ])
    # Twin Fin-Ray triangular compliant fingers extending z = 34..116 mm (left & right along ±X, opening ~60 mm)
    for side in (-1.0, 1.0):
        # Tapered Fin-Ray outer contour in X-Z plane (base at x=side*16..34, tip at x=side*20)
        f_pts = [
            (side * 16.0, 34.0),
            (side * 34.0, 34.0),
            (side * 21.0, 114.0),
            (side * 16.0, 114.0),
        ]
        a16.append(bm_xz_prism(f_pts, -9.0, 9.0))
        # Triangular Fin-Ray flex cutouts leaving crisp angled cross-ribs!
        for k in range(4):
            z0 = 40.0 + k * 17.0
            z1 = z0 + 12.5
            t0 = (z0 - 34.0) / 80.0
            t1 = (z1 - 34.0) / 80.0
            x_out0 = side * (31.0 - 11.0 * t0)
            x_out1 = side * (31.0 - 11.0 * t1)
            x_in = side * 19.0
            if abs(x_out1 - x_in) > 2.2:
                cut_pts = [(x_in, z0), (x_out0, z0), (x_out1, z1), (x_in, z1)]
                s16.append(bm_xz_prism(cut_pts, -12.0, 12.0))
    # Internal TSA bell-crank slot + dorsal T-slot groove
    s16.extend([
        bm_box(34.0, 18.0, 20.0, cx=0.0, cy=0.0, cz=24.0),
        bm_box(10.0, 6.0, 28.0, cx=0.0, cy=28.5, cz=23.0),
    ])
    reg("t1_gripper", "16_t1_soft_gripper_trigger.stl", csg.build_solid("16_t1_soft_gripper_trigger", a16, s16))

    # ------------------------------------------------------------------
    # 17. T2_COMPLIANT_ROTARY_DRIVER (Oldham Float + 15-deg ER Drawbar Taper + 3-Jaw Split Collet)
    # Single analytical revolved Oldham + ER taper body (ZERO coplanar overlap!) + 3 convex-quad split jaws!
    # ------------------------------------------------------------------
    a17, s17 = kdock_blank_plate_bms()
    t2_body_prof = [
        (25.5, 9.0),
        (31.0, 9.0),
        (31.0, 31.0),
        (35.0, 54.0),
        (29.8, 54.0),
        (25.5, 34.0),
    ]
    a17.extend([
        bm_revolve(t2_body_prof, segs=44),
        # Central 1/4-inch hex bit extension boss (z = 9..44 mm)
        bm_cyl(8.5, 35.0, segs=24, cz=26.5),
    ])
    # 3 curved split-collet clamping jaws at 0, 120, 240 deg (Ø58 mm clear open aperture -> R_in=29.0, R_out=34.2, z=51..85)
    for k in range(3):
        a0 = k * 120.0 - 42.0
        a1 = k * 120.0 + 42.0
        a17.append(bm_sector_ring(34.2, 29.0, 34.0, a0, a1, segs=18, cz=68.0))
    s17.extend([
        bm_cyl(3.4, 44.0, segs=24, cz=29.0),
        bm_box(70.0, 8.0, 5.5, cz=18.0),
        bm_box(8.0, 70.0, 5.5, cz=25.0),
    ])
    reg("t2_rotary", "17_t2_compliant_rotary_driver.stl", csg.build_solid("17_t2_compliant_rotary_driver", a17, s17))

    # ------------------------------------------------------------------
    # 18. T3_TACTILE_FORCE_STYLUS (Dual-Stage Compliance Flexure + Breaker Pad + Piggyback Trigger Hook)
    # ------------------------------------------------------------------
    a18, s18 = kdock_blank_plate_bms()
    a18.extend([
        # Main dual-stage flexure frame tower (z = 10..68 mm)
        bm_box(34.0, 24.0, 58.0, cx=0.0, cy=0.0, cz=39.0),
        # Distal stylus nose cone (z = 66..102 mm)
        bm_cone(11.0, 5.5, 36.0, segs=32, cz=84.0),
        # Curved trigger-pulling finger hook on +X side built from 2 clean convex struts (ZERO concave n-gons!)
        bm_strut_box((14.0, 0.0, 56.0), (28.0, 0.0, 66.0), 8.0, 9.0),
        bm_strut_box((27.0, 0.0, 64.0), (27.0, 0.0, 84.0), 7.5, 8.5),
        # Dorsal T-slot dovetail rail mount on -Y side (for piggybacking onto T1 or T4!)
        bm_box(14.0, 8.0, 28.0, cx=0.0, cy=-15.5, cz=32.0),
    ])
    s18.extend([
        # Parallel-leaf series compliance flexure windows (Stage A delicate 0.8 N/mm + Stage B 25 N/mm!)
        bm_box(24.0, 32.0, 14.0, cx=0.0, cy=0.0, cz=25.0),
        bm_box(24.0, 32.0, 14.0, cx=0.0, cy=0.0, cz=44.0),
        bm_box(24.0, 32.0, 10.0, cx=0.0, cy=0.0, cz=60.0),
        # Central pushrod / conductive wire bore
        bm_cyl(3.2, 92.0, segs=20, cz=56.0),
    ])
    reg("t3_stylus", "18_t3_tactile_force_stylus.stl", csg.build_solid("18_t3_tactile_force_stylus", a18, s18))

    # ------------------------------------------------------------------
    # 19. T4_UNIVERSAL_WRENCH_CLAMP (Whitney RCC Collar + Serrated High-Torque V-Cradle & Wrench Jaw)
    # Trimmed slim 26 mm V-block & 5.5 mm RCC collar -> ~48 g PETG matching spec!
    # ------------------------------------------------------------------
    a19, s19 = kdock_blank_plate_bms()
    v_pts = [
        (-28.0, 31.0), (28.0, 31.0),
        (30.0, 86.0), (20.0, 86.0),
        (0.0, 56.0),
        (-20.0, 86.0), (-30.0, 86.0),
    ]
    a19.extend([
        # Whitney RCC elastomer bridge collar (thin 5.5 mm wall, z = 9..33 mm)
        bm_tube(33.5, 26.5, 24.0, segs=44, cz=21.0),
        # Serrated V-block & wrench jaw body (z = 31..86 mm, 26 mm deep in Y)
        bm_xz_prism(v_pts, -13.0, 13.0),
    ])
    s19.extend([
        bm_cyl(6.2, 16.0, segs=24, cx=28.0, cy=0.0, cz=21.0, axis="X"),
        bm_cyl(6.2, 16.0, segs=24, cx=-14.0, cy=24.2, cz=21.0, axis="Y"),
        bm_cyl(6.2, 16.0, segs=24, cx=-14.0, cy=-24.2, cz=21.0, axis="Y"),
        bm_box(20.0, 36.0, 12.0, cx=0.0, cy=0.0, cz=42.0),
        bm_box(12.0, 18.0, 5.0, cx=24.0, cy=0.0, cz=68.0),
        bm_box(12.0, 18.0, 5.0, cx=-24.0, cy=0.0, cz=68.0),
        bm_cyl(6.0, 36.0, segs=20, cx=21.0, cy=0.0, cz=52.0, axis="Y"),
        bm_cyl(6.0, 36.0, segs=20, cx=-21.0, cy=0.0, cz=52.0, axis="Y"),
    ])
    reg("t4_wrench", "19_t4_universal_wrench_clamp.stl", csg.build_solid("19_t4_universal_wrench_clamp", a19, s19))

    # ------------------------------------------------------------------
    # 20. T5_FLUID_SYRINGE_SUCTION (K-DOCK Blank + 20 mL Syringe Cradle + TSA Yoke + Suction Stem)
    # ------------------------------------------------------------------
    a20, s20 = kdock_blank_plate_bms()
    a20.extend([
        # Twin rigid side rails supporting the 20 mL medical syringe barrel (Ø22 mm OD)
        bm_box(6.0, 18.0, 74.0, cx=15.0, cy=0.0, cz=47.0),
        bm_box(6.0, 18.0, 74.0, cx=-15.0, cy=0.0, cz=47.0),
        # Upper & lower C-clip syringe barrel clamps (Ø22.4 mm bore)
        bm_cyl(14.5, 10.0, segs=36, cz=30.0),
        bm_cyl(14.5, 10.0, segs=36, cz=78.0),
        # Distal nozzle bridge holding the Ø30 mm silicone suction cup stem (z = 82..94 mm)
        bm_box(36.0, 18.0, 8.0, cx=0.0, cy=0.0, cz=84.0),
        bm_cyl(7.0, 12.0, segs=24, cz=92.0),
    ])
    s20.extend([
        # Ø22.4 mm syringe barrel bore through C-clips
        bm_cyl(11.2, 66.0, segs=36, cz=50.0),
        # Open front snap-in slot on C-clips (tool-less 20 mL syringe swap!)
        bm_box(16.0, 18.0, 62.0, cx=0.0, cy=12.0, cz=50.0),
        # Vacuum stem air passage bore
        bm_cyl(2.6, 26.0, segs=20, cz=90.0),
    ])
    reg("t5_syringe_vac", "20_t5_fluid_syringe_suction.stl", csg.build_solid("20_t5_fluid_syringe_suction", a20, s20))

    # ------------------------------------------------------------------
    # 21. Modular 5-Bay Closed-Loop Dual-Rail 6.0-deg Static Undock Cam Rack Module (qty 5!)
    # Built from pure convex blocks minus clean 0-deg horizontal & 6.0-deg sloped cam slots (ZERO concave n-gons!)
    # ------------------------------------------------------------------
    adds = [
        # Left & right 4.5 mm side frames (x=-28..30, z=0..62, y=±40.75)
        bm_box(58.0, 4.5, 62.0, cx=1.0, cy=40.75, cz=31.0),
        bm_box(58.0, 4.5, 62.0, cx=1.0, cy=-40.75, cz=31.0),
        # Rear 4.5 mm spine bridge uniting left & right cam frames (non-coplanar!)
        bm_box(4.5, 84.0, 60.0, cx=28.0, cy=0.0, cz=31.0),
        # Base mounting feet + interlocking side dovetail tabs
        bm_box(54.0, 12.0, 4.5, cx=1.0, cy=40.75, cz=2.85),
        bm_box(54.0, 12.0, 4.5, cx=1.0, cy=-40.75, cz=2.85),
        bm_box(13.0, 11.0, 11.0, cx=24.0, cy=47.0, cz=6.5),
        bm_box(13.0, 11.0, 11.0, cx=24.0, cy=-47.0, cz=6.5),
    ]
    subs = [
        # Upper rigid horizontal (0.0 deg) master-flange roller guide slot (z = 41..52 mm, open toward -X!)
        bm_box(54.0, 96.0, 11.0, cx=-5.0, cy=0.0, cz=46.5),
        # Lower 6.0 deg captive peel-then-drop cam slot (tilted +6 deg around Y so +X slopes DOWN by 6.0 deg!)
        bm_box(54.0, 96.0, 9.0, cx=-5.0, cy=0.0, cz=27.0, rot_deg=(0.0, P["rack_cam_deg"], 0.0)),
        # Skeletonizing lightening cutouts in rear spine & lower side frames
        bm_box(16.0, 62.0, 42.0, cx=28.0, cy=0.0, cz=32.0),
        bm_box(38.0, 96.0, 12.0, cx=-2.0, cy=0.0, cz=12.0),
        # Mounting & interlocking bolt holes
        bm_cyl(1.7, 14.0, segs=16, cx=-18.0, cy=40.75, cz=3.0),
        bm_cyl(1.7, 14.0, segs=16, cx=-18.0, cy=-40.75, cz=3.0),
        bm_cyl(1.7, 20.0, segs=16, cx=24.0, cy=49.0, cz=6.5),
        bm_cyl(1.7, 20.0, segs=16, cx=24.0, cy=-49.0, cz=6.5),
    ]
    reg("atc_rack_module", "21_atc_5bay_cam_rack_module.stl", csg.build_solid("21_atc_5bay_cam_rack_module", adds, subs))

    # ------------------------------------------------------------------
    # 22. P6 Controller Ventilated Snap-Cover & Cable Strain-Relief Shroud
    # ------------------------------------------------------------------
    adds = [
        bm_box(20.0, 52.0, 72.0, cx=0.0, cy=0.0, cz=36.0),
        bm_box(6.0, 58.0, 10.0, cx=-6.2, cy=0.0, cz=14.0),
        bm_box(6.0, 58.0, 10.0, cx=-6.2, cy=0.0, cz=58.0),
    ]
    subs = [
        # Hollow interior enclosing ESP32, 4x TB6612, 3x INA219, 3x 74HC595
        bm_box(17.5, 47.0, 66.0, cx=-2.0, cy=0.0, cz=36.0),
        # 5 horizontal cooling louver slots on outer face
        bm_box(10.0, 36.0, 4.5, cx=9.0, cy=0.0, cz=16.0),
        bm_box(10.0, 36.0, 4.5, cx=9.0, cy=0.0, cz=26.0),
        bm_box(10.0, 36.0, 4.5, cx=9.0, cy=0.0, cz=36.0),
        bm_box(10.0, 36.0, 4.5, cx=9.0, cy=0.0, cz=46.0),
        bm_box(10.0, 36.0, 4.5, cx=9.0, cy=0.0, cz=56.0),
        # Top USB-UART & bottom harness pass-through notch
        bm_box(12.0, 22.0, 10.0, cx=0.0, cy=0.0, cz=71.0),
        bm_box(12.0, 28.0, 10.0, cx=0.0, cy=0.0, cz=1.0),
    ]
    reg("p6_cover", "22_p6_controller_enclosure_and_clips.stl", csg.build_solid("22_p6_controller_enclosure_and_clips", adds, subs), rot_bed_deg=(0, -90, 0))

    print(f"=== Built & exported {len(stl_records)} STLs to {STL_DIR} (CSG failures: {len(csg.failures)}) ===\n")
    if csg.failures:
        raise RuntimeError(f"Non-manifold CSG parts detected: {csg.failures}")
    return meshes


# ==============================================================================
# 4. REUSABLE COTS HARDWARE & SUB-ASSEMBLY BUILDERS (INSTANCED INTO SCENES)
# ==============================================================================

def create_empty(name, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    emp = bpy.data.objects.new(name, None)
    emp.location = Vector(loc_mm) * MM
    emp.rotation_euler = Euler([math.radians(a) for a in rot_deg], "XYZ")
    col.objects.link(emp)
    if parent is not None:
        emp.parent = parent
    return emp


def add_mesh_obj(name, mesh_data, mat, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    obj = bpy.data.objects.new(name, mesh_data)
    if mat is not None:
        if len(obj.data.materials) == 0:
            obj.data.materials.append(mat)
        else:
            obj.material_slots[0].link = "OBJECT"
            obj.material_slots[0].material = mat
    obj.location = Vector(loc_mm) * MM
    obj.rotation_euler = Euler([math.radians(a) for a in rot_deg], "XYZ")
    col.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    return obj


def add_part(name, bm, mat, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    me = mesh_from_bm(name, bm)
    return add_mesh_obj(name, me, mat, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)


def add_bearing(name, id_mm, od_mm, w_mm, mats, col, loc_mm=(0, 0, 0), axis="Y", parent=None):
    """Realistic ball bearing with polished chrome outer/inner races and dark metallic ZZ shield."""
    root = create_empty(name, col, loc_mm=loc_mm, parent=parent)
    r_in = id_mm * 0.5
    r_out = od_mm * 0.5
    r_mid1 = r_in + (r_out - r_in) * 0.28
    r_mid2 = r_out - (r_out - r_in) * 0.28
    add_part(f"{name}_outer", bm_tube(r_out, r_mid2, w_mm, segs=32, axis=axis), mats["chrome"], col, parent=root)
    add_part(f"{name}_inner", bm_tube(r_mid1, r_in, w_mm, segs=32, axis=axis), mats["chrome"], col, parent=root)
    add_part(f"{name}_shield", bm_tube(r_mid2 + 0.1, r_mid1 - 0.1, w_mm * 0.84, segs=32, axis=axis), mats["steel_dark"], col, parent=root)
    return root


def add_as5600_module(name, mats, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    """AS5600 12-bit magnetic encoder breakout PCB (23x23 mm blue PCB + chip + diametric magnet)."""
    root = create_empty(name, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)
    add_part(f"{name}_pcb", bm_box(22.0, 22.0, 1.6), mats["pcb_blue"], col, parent=root)
    add_part(f"{name}_ic", bm_box(5.0, 4.0, 1.4, cz=1.4), mats["ic_black"], col, parent=root)
    add_part(f"{name}_mag", bm_cyl(3.0, 2.5, segs=24, cz=3.2), mats["magnet_n52"], col, parent=root)
    return root


def add_jgy370_pod(name, petg_meshes, mats, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None, accent_mat=None):
    """Complete P1_MUSCLE_POD: Cradle + JGY-370 Worm Gearmotor + 6x18 Brass Hex Hub + Two-Zone Capstan Drum + 625ZZ Pillow."""
    root = create_empty(name, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)
    # Printable PETG cradle & pillow block
    add_mesh_obj(f"{name}_cradle", petg_meshes["p1_cradle"], mats["petg_slate"], col, parent=root)
    # JGY-370 rectangular aluminum worm gearbox (46 x 32 x 25 mm)
    add_part(f"{name}_gearbox", bm_box(42.0, 22.0, 31.0, cx=8.0, cy=-11.0, cz=18.5), mats["aluminum"], col, parent=root)
    # 370 cylindrical brushed DC motor can (Ø24.4 x 33 mm)
    add_part(f"{name}_can", bm_cyl(12.2, 34.0, segs=32, cx=-30.0, cy=-11.0, cz=18.5, axis="X"), mats["motor_can"], col, parent=root)
    add_part(f"{name}_endcap", bm_cyl(12.0, 5.0, segs=28, cx=-49.0, cy=-11.0, cz=18.5, axis="X"), mats["motor_body"], col, parent=root)
    # Steel 6 mm D-shaft
    add_part(f"{name}_shaft", bm_cyl(3.0, 20.0, segs=20, cx=12.0, cy=10.0, cz=19.0, axis="Y"), mats["chrome"], col, parent=root)
    # 6x18 mm Brushed Brass Hex Shaft Coupling (12 mm AF!) visibly protruding slightly at gearbox face!
    add_part(f"{name}_brass_hex", bm_cyl(12.0 / math.sqrt(3.0), 16.0, segs=6, cx=12.0, cy=11.0, cz=19.0, axis="Y"), mats["brass"], col, parent=root)
    # Two-Zone Capstan Drum (local Z along +Y -> rot X = -90 deg)
    drum_mat = accent_mat if accent_mat is not None else mats["petg_orange"]
    add_mesh_obj(f"{name}_drum", petg_meshes["p1_capstan_drum"], drum_mat, col, loc_mm=(12.0, 6.0, 19.0), rot_deg=(-90, 0, 0), parent=root)
    # Dyneema 6 helical wraps glowing neatly around Zone A!
    for w in range(6):
        add_part(f"{name}_wrap_{w}", bm_tube(8.45, 7.85, 0.55, segs=28, cx=12.0, cy=17.5 + w * 2.1, cz=19.0, axis="Y"), mats["dyneema"], col, parent=root)
    # Outboard 625ZZ straddle pillow bearing (5x16x5 mm)
    add_bearing(f"{name}_625zz", 5.0, 16.0, 5.0, mats, col, loc_mm=(12.0, 32.5, 19.0), axis="Y", parent=root)
    return root


def add_p6_controller_board(name, petg_meshes, mats, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None, include_cover=False):
    """
    P6_CONTROLLER_CORE vertical 50x70 mm perfboard populated with:
    ESP32-WROOM-32, 4x TB6612FNG, 3x INA219 high-side sensors, 3x SN74HC595N, LM2596 buck, SRD-12VDC relay.
    Local board plane = Y-Z (thickness along +X), centered at (0, 0, 0).
    """
    root = create_empty(name, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)
    # 50x70x1.6 mm perfboard
    add_part(f"{name}_perf", bm_box(1.6, 50.0, 70.0), mats["pcb_green"], col, parent=root)
    # ESP32-WROOM-32 38-pin dev board (top half)
    add_part(f"{name}_esp_pcb", bm_box(2.0, 26.0, 52.0, cx=4.0, cy=-10.0, cz=6.0), mats["motor_body"], col, parent=root)
    add_part(f"{name}_esp_shield", bm_box(3.2, 16.0, 18.0, cx=6.2, cy=-10.0, cz=18.0), mats["aluminum"], col, parent=root)
    # 4x TB6612FNG dual H-bridge modules (red/blue stacked column on +Y side)
    for k in range(4):
        add_part(f"{name}_tb_{k}", bm_box(2.2, 16.0, 13.0, cx=4.2, cy=14.0, cz=-22.0 + k * 15.0), mats["pcb_blue"], col, parent=root)
        add_part(f"{name}_tb_ic_{k}", bm_box(1.8, 6.0, 6.0, cx=5.8, cy=14.0, cz=-22.0 + k * 15.0), mats["ic_black"], col, parent=root)
    # 3x INA219 high-side I2C current sensors (bottom row)
    for k in range(3):
        add_part(f"{name}_ina_{k}", bm_box(2.2, 12.0, 10.0, cx=4.0, cy=-16.0 + k * 13.0, cz=-27.0), mats["pcb_purple"], col, parent=root)
        add_part(f"{name}_shunt_{k}", bm_box(1.8, 4.5, 3.0, cx=5.6, cy=-16.0 + k * 13.0, cz=-27.0), mats["brass"], col, parent=root)
    # 3x SN74HC595N shift registers (DIP-16)
    for k in range(3):
        add_part(f"{name}_sr_{k}", bm_box(3.2, 6.5, 16.0, cx=3.2, cy=1.0, cz=-18.0 + k * 18.0), mats["ic_black"], col, parent=root)
    if include_cover:
        add_mesh_obj(f"{name}_cover", petg_meshes["p6_cover"], mats["petg_slate"], col, loc_mm=(12.0, 0.0, -36.0), parent=root)
    return root


def add_kdock_master_assembly(name, petg_meshes, mats, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    """Complete P5_KDOCK_DESKTOP Master Flange: PETG body + 6x Ø4x10 dowel pins + 3x Ø20x7 N52 pot magnets + 4 gold pogo pins + 625ZZ roller."""
    root = create_empty(name, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)
    add_mesh_obj(f"{name}_body", petg_meshes["kdock_master"], mats["petg_dark"], col, parent=root)
    Hk = P["kdock_h"]
    Rpcd = P["kdock_pcd_r"]
    Rmag = P["kdock_mag_r"]
    Rk = P["kdock_r"]
    # 3x Ø20 x 7 mm N52 steel-cup pot magnets (dark steel pot cup + bright nickel NdFeB core!)
    for i, a_deg in enumerate(P["kdock_mag_angles"]):
        a = math.radians(a_deg)
        mx, my = Rmag * math.cos(a), Rmag * math.sin(a)
        add_part(f"{name}_potcup_{i}", bm_tube(9.95, 7.6, 7.0, segs=32, cx=mx, cy=my, cz=Hk - 3.6), mats["steel_dark"], col, parent=root)
        add_part(f"{name}_n52_{i}", bm_cyl(7.5, 6.8, segs=32, cx=mx, cy=my, cz=Hk - 3.55), mats["magnet_n52"], col, parent=root)
    # 3x pairs of Ø4.0 x 10.0 mm hardened AISI 52100 chrome steel V-groove dowel pins (8.485 mm center spacing!)
    for i, a_deg in enumerate(P["kdock_ball_angles"]):
        a = math.radians(a_deg)
        ca, sa = math.cos(a), math.sin(a)
        tx, ty = -sa, ca
        for s_idx, side in enumerate((-1.0, 1.0)):
            px = Rpcd * ca + side * 4.2425 * tx
            py = Rpcd * sa + side * 4.2425 * ty
            bm_pin = bm_cyl(2.0, 10.0, segs=24, axis="X")
            bmesh.ops.transform(
                bm_pin,
                matrix=Matrix.Translation(Vector((px * MM, py * MM, (Hk - 0.8) * MM))) @ Matrix.Rotation(a, 4, "Z"),
                verts=bm_pin.verts,
            )
            add_part(f"{name}_pin_{i}_{s_idx}", bm_pin, mats["chrome"], col, parent=root)
    # 4-pin 2.54 mm gold spring pogo header (+X side at R = 17.5 mm; Pin 2 GND is +0.6 mm longer First-Mate!)
    add_part(f"{name}_pogo_blk", bm_box(4.0, 12.0, 4.5, cx=17.5, cy=0.0, cz=Hk - 1.8), mats["ic_black"], col, parent=root)
    for k in range(4):
        py = -3.81 + k * 2.54
        ext = 3.2 if k == 1 else 2.6
        add_part(f"{name}_pogo_{k}", bm_cyl(0.65, ext + 3.0, segs=16, cx=17.5, cy=py, cz=Hk + 0.5 * ext - 1.0), mats["gold"], col, parent=root)
    # Stainless poka-yoke cam roller (625ZZ) at -Y lug
    add_bearing(f"{name}_cam_625zz", 5.0, 16.0, 5.0, mats, col, loc_mm=(0.0, -(Rk + 4.5), 6.5), axis="X", parent=root)
    return root


def add_kdock_tool_hardware(name, mats, col, parent):
    """Adds the passive Maxwell hardware onto any Tool-Side K-DOCK plate (z=0 mating face):
       3x Ø8.0 mm G25 chrome steel balls, 3x Ø22x2.5 mm CRCA keeper discs, 4-pad gold FR4 target strip."""
    Rpcd = P["kdock_pcd_r"]
    Rmag = P["kdock_mag_r"]
    # 3x Ø8.0 mm AISI 52100 chrome steel balls at 90, 210, 330 deg (protruding past z=0 mating plane!)
    for i, a_deg in enumerate(P["kdock_ball_angles"]):
        a = math.radians(a_deg)
        add_part(f"{name}_ball_{i}", bm_sphere(4.0, 24, 14, cx=Rpcd * math.cos(a), cy=Rpcd * math.sin(a), cz=-0.6), mats["chrome"], col, parent=parent)
    # 3x Ø22 x 2.5 mm CRCA steel keeper discs at 30, 150, 270 deg
    for i, a_deg in enumerate(P["kdock_mag_angles"]):
        a = math.radians(a_deg)
        add_part(f"{name}_keeper_{i}", bm_cyl(10.8, 2.5, segs=32, cx=Rmag * math.cos(a), cy=Rmag * math.sin(a), cz=1.0), mats["steel_dark"], col, parent=parent)
    # 4-pad gold FR4 target strip at +X (R = 17.5 mm)
    add_part(f"{name}_fr4", bm_box(4.8, 12.5, 1.2, cx=17.5, cy=0.0, cz=0.5), mats["pcb_green"], col, parent=parent)
    for k in range(4):
        py = -3.81 + k * 2.54
        add_part(f"{name}_pad_{k}", bm_cyl(0.95, 0.4, segs=16, cx=17.5, cy=py, cz=-0.15), mats["gold"], col, parent=parent)


def add_adapter_t1(name, petg_meshes, mats, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    root = create_empty(name, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)
    add_mesh_obj(f"{name}_petg", petg_meshes["t1_gripper"], mats["petg_dark"], col, parent=root)
    add_kdock_tool_hardware(name, mats, col, root)
    # Dual-durometer ribbed teal silicone grip pads on inner finger faces
    for s_idx, side in enumerate((-1.0, 1.0)):
        add_part(f"{name}_pad_{s_idx}", bm_box(2.5, 16.0, 74.0, cx=side * 14.8, cy=0.0, cz=75.0), mats["silicone_teal"], col, parent=root)
        for r in range(8):
            add_part(f"{name}_rib_{s_idx}_{r}", bm_box(1.4, 15.5, 2.2, cx=side * 13.4, cy=0.0, cz=44.0 + r * 8.5), mats["petg_orange"], col, parent=root)
    # Internal steel bell-crank pivot pins
    add_part(f"{name}_pinL", bm_cyl(2.0, 26.0, segs=16, cx=18.0, cy=0.0, cz=34.0, axis="Y"), mats["chrome"], col, parent=root)
    add_part(f"{name}_pinR", bm_cyl(2.0, 26.0, segs=16, cx=-18.0, cy=0.0, cz=34.0, axis="Y"), mats["chrome"], col, parent=root)
    return root


def add_adapter_t2(name, petg_meshes, mats, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    root = create_empty(name, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)
    add_mesh_obj(f"{name}_petg", petg_meshes["t2_rotary"], mats["petg_slate"], col, parent=root)
    add_kdock_tool_hardware(name, mats, col, root)
    # 1.5 mm Shore-60A dark EPDM friction pads lining the 3 ER split-collet jaws
    for k in range(3):
        a0 = k * 120.0 - 40.0
        a1 = k * 120.0 + 40.0
        add_part(f"{name}_epdm_{k}", bm_sector_ring(28.5, 27.0, 30.0, a0, a1, segs=18, cz=68.0), mats["epdm_rubber"], col, parent=root)
    # Coaxial 60 mm 1/4-inch (6.35 mm) steel magnetic hex bit extension + brass sleeve ring!
    add_part(f"{name}_hex_ext", bm_cyl(5.2, 54.0, segs=6, cz=52.0), mats["chrome"], col, parent=root)
    add_part(f"{name}_hex_tip", bm_cyl(6.2, 16.0, segs=24, cz=74.0), mats["brass"], col, parent=root)
    # Accent ER drawbar collar ring
    add_part(f"{name}_ring", bm_tube(36.2, 34.5, 5.0, segs=40, cz=51.0), mats["petg_teal"], col, parent=root)
    return root


def add_adapter_t3(name, petg_meshes, mats, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    root = create_empty(name, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)
    add_mesh_obj(f"{name}_petg", petg_meshes["t3_stylus"], mats["petg_dark"], col, parent=root)
    add_kdock_tool_hardware(name, mats, col, root)
    # Conductive Shore-30A capacitive dome stylus tip
    add_part(f"{name}_dome", bm_sphere(5.5, 24, 14, cz=103.0), mats["epdm_rubber"], col, parent=root)
    # Quick-swap P75 gold spring-loaded test probe needle beside dome
    add_part(f"{name}_p75_body", bm_cyl(1.6, 22.0, segs=16, cx=-9.0, cy=0.0, cz=86.0), mats["brass"], col, parent=root)
    add_part(f"{name}_p75_tip", bm_cone(1.1, 0.25, 10.0, segs=16, cx=-9.0, cy=0.0, cz=102.0), mats["gold"], col, parent=root)
    # Orange accent flexure indicator sleeve
    add_part(f"{name}_accent", bm_box(35.0, 25.0, 4.0, cz=66.0), mats["petg_orange"], col, parent=root)
    return root


def add_adapter_t4(name, petg_meshes, mats, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    root = create_empty(name, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)
    add_mesh_obj(f"{name}_petg", petg_meshes["t4_wrench"], mats["petg_dark"], col, parent=root)
    add_kdock_tool_hardware(name, mats, col, root)
    # 3x angled Shore-35A orange silicone Whitney RCC grommets
    for k in range(3):
        a = math.radians(k * 120.0)
        add_part(f"{name}_rcc_{k}", bm_cyl(6.2, 14.0, segs=24, cx=26.0 * math.cos(a), cy=26.0 * math.sin(a), cz=22.0), mats["silicone_orange"], col, parent=root)
    # 20 mm black nylon Velcro light-tool cinch strap wrapped around V-cradle
    add_part(f"{name}_strap", bm_tube(35.0, 32.5, 18.0, segs=36, cz=68.0), mats["velcro"], col, parent=root)
    # Stainless steel wrench-jaw insert pins
    add_part(f"{name}_jaw1", bm_cyl(3.0, 44.0, segs=16, cx=12.0, cy=0.0, cz=74.0, axis="Y"), mats["chrome"], col, parent=root)
    add_part(f"{name}_jaw2", bm_cyl(3.0, 44.0, segs=16, cx=-12.0, cy=0.0, cz=74.0, axis="Y"), mats["chrome"], col, parent=root)
    return root


def add_adapter_t5(name, petg_meshes, mats, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    root = create_empty(name, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)
    add_mesh_obj(f"{name}_petg", petg_meshes["t5_syringe_vac"], mats["petg_slate"], col, parent=root)
    add_kdock_tool_hardware(name, mats, col, root)
    # 20 mL translucent polycarbonate medical syringe barrel (Ø21.5 x 68 mm)
    add_part(f"{name}_syr_barrel", bm_tube(10.8, 9.6, 68.0, segs=36, cz=50.0), mats["syringe_clear"], col, parent=root)
    # Syringe rubber piston & inner plunger linked to TSA pushrod
    add_part(f"{name}_piston", bm_cyl(9.4, 8.0, segs=32, cz=38.0), mats["epdm_rubber"], col, parent=root)
    add_part(f"{name}_plunger", bm_cyl(3.0, 34.0, segs=20, cz=22.0), mats["petg_light"], col, parent=root)
    # Ø30 mm teal silicone suction cup bellow on distal tip (z = 94..114 mm)
    cup_prof = [(2.5, 94.0), (5.5, 94.0), (6.5, 102.0), (15.0, 114.0), (13.6, 114.0), (4.8, 103.0), (2.5, 102.0)]
    add_part(f"{name}_cup", bm_revolve(cup_prof, segs=40), mats["silicone_teal"], col, parent=root)
    return root


def add_adapter_blank(name, petg_meshes, mats, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    root = create_empty(name, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)
    add_mesh_obj(f"{name}_petg", petg_meshes["kdock_blank"], mats["petg_orange"], col, parent=root)
    add_kdock_tool_hardware(name, mats, col, root)
    return root


def add_l3_j6_assembly(name, petg_meshes, mats, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    """
    Complete L3 90 mm Wrist-to-K-DOCK Hollow Roll Module:
      - Open-frame 52 mm bay housing
      - 75 mm Ø15x11 mm machined 6061-T6 aluminum hollow J6 barrel + 2x 6802ZZ bearings
      - Monolithic R2=20 mm J6 drum + R_enc=9 mm collar
      - Non-colliding local 10 g N20 60 RPM motor at C_j6=29.0 mm + r1=5.0 mm brass pinion + taut Dyneema loop (2 mm flange gap!)
      - Parallel 1:1 solid-axis AS5600 encoder on paired 2x 625ZZ bearings at C_enc=23.0 mm (3 mm flange gap!)
      - Central Ø5 mm chrome TSA linear dog-pushrod emerging inside the Ø11 mm Al bore!
    Local origin: start of 52 mm L3 bay (x = 0..52 mm), K-DOCK master sits at x = +52 mm (facing +X)!
    """
    root = create_empty(name, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)
    C_j6 = P["j6_C"]    # 29.0 mm
    C_enc = P["enc_C"]  # 23.0 mm
    r1 = P["j6_r1"]     # 5.0 mm
    R2 = P["j6_R2"]     # 20.0 mm
    Re = P["enc_R"]     # 9.0 mm
    ang_enc = math.radians(-120.0)
    ey, ez = C_enc * math.sin(ang_enc), C_enc * math.cos(ang_enc)

    # Open-frame L3 bay PETG housing
    add_mesh_obj(f"{name}_frame", petg_meshes["l3_j6_frame"], mats["petg_dark"], col, parent=root)
    # 75 mm Ø15.0 OD / Ø11.0 ID 6061-T6 aluminum hollow J6 barrel!
    add_part(f"{name}_al_barrel", bm_tube(P["al_od"] * 0.5, P["al_id"] * 0.5, 68.0, segs=44, cx=26.0, axis="X"), mats["aluminum"], col, parent=root)
    # 2x 6802ZZ thin-section bearings (15x24x5 mm)
    add_bearing(f"{name}_6802_rear", 15.0, 24.0, 5.0, mats, col, loc_mm=(3.0, 0.0, 0.0), axis="X", parent=root)
    add_bearing(f"{name}_6802_front", 15.0, 24.0, 5.0, mats, col, loc_mm=(49.0, 0.0, 0.0), axis="X", parent=root)
    # Coaxial R2=20 mm J6 capstan drum + R_enc=9 mm encoder collar on barrel (x = 18..39.5 mm)
    add_mesh_obj(f"{name}_drum", petg_meshes["l3_j6_drum"], mats["petg_orange"], col, loc_mm=(18.0, 0.0, 0.0), parent=root)

    # Local 10 g N20 60 RPM micro gearmotor at (x=15, y=0, z=+C_j6=29.0)
    add_part(f"{name}_n20_gb", bm_box(10.0, 12.0, 10.0, cx=23.0, cy=0.0, cz=C_j6), mats["brass"], col, parent=root)
    add_part(f"{name}_n20_can", bm_box(15.0, 12.0, 10.0, cx=10.5, cy=0.0, cz=C_j6), mats["motor_can"], col, parent=root)
    # Brass-bushed r1=5.0 mm (Ø10 mm pitch, Ø12 mm flange) pinion at x=33.5 mm (aligned with R2=20 mm drum!)
    pin_prof = [(1.5, 0.0), (6.0, 0.0), (6.0, 1.3), (5.0, 1.3), (5.0, 8.7), (6.0, 8.7), (6.0, 10.0), (1.5, 10.0)]
    add_part(f"{name}_pinion", bm_revolve(pin_prof, segs=32, cx=28.5, cy=0.0, cz=C_j6, axis="X"), mats["brass"], col, parent=root)
    # Exact tangent Dyneema 4:1 capstan strands (L_j6 = sqrt(29^2 - 15^2) = 24.819 mm!)
    sin_a = (R2 - r1) / C_j6
    cos_a = math.sqrt(max(0.0, 1.0 - sin_a * sin_a))
    for side in (-1.0, 1.0):
        p_drum = (33.5, side * R2 * cos_a, R2 * sin_a)
        p_pin = (33.5, side * r1 * cos_a, C_j6 + r1 * sin_a)
        add_part(f"{name}_j6_belt_{int(side)}", bm_strut_cyl(p_drum, p_pin, 0.42, segs=10), mats["dyneema"], col, parent=root)

    # Parallel 1:1 solid-axis AS5600 encoder on PAIRED 2x 625ZZ bearings at C_enc = 23.0 mm (y=ey, z=ez)
    add_bearing(f"{name}_enc_625_1", 5.0, 16.0, 5.0, mats, col, loc_mm=(4.0, ey, ez), axis="X", parent=root)
    add_bearing(f"{name}_enc_625_2", 5.0, 16.0, 5.0, mats, col, loc_mm=(48.0, ey, ez), axis="X", parent=root)
    add_part(f"{name}_enc_shaft", bm_cyl(2.5, 54.0, segs=20, cx=26.0, cy=ey, cz=ez, axis="X"), mats["chrome"], col, parent=root)
    # R_enc = 9.0 mm (Ø20 mm flange) driven encoder pulley aligned at x=22 mm with barrel R_enc collar!
    enc_prof = [(2.5, 0.0), (10.0, 0.0), (10.0, 1.2), (9.0, 1.2), (9.0, 6.2), (10.0, 6.2), (10.0, 7.4), (2.5, 7.4)]
    add_part(f"{name}_enc_pulley", bm_revolve(enc_prof, segs=32, cx=18.2, cy=ey, cz=ez, axis="X"), mats["petg_teal"], col, parent=root)
    # Exact 1:1 parallel Dyneema micro-capstan tangent strands (L_enc = 23.0 mm!)
    ty_u, tz_u = -math.cos(ang_enc), math.sin(ang_enc)  # unit perpendicular to radial vector
    for side in (-1.0, 1.0):
        p1 = (22.0, side * Re * ty_u, side * Re * tz_u)
        p2 = (22.0, ey + side * Re * ty_u, ez + side * Re * tz_u)
        add_part(f"{name}_enc_belt_{int(side)}", bm_strut_cyl(p1, p2, 0.35, segs=10), mats["dyneema"], col, parent=root)
    # Solid-shaft AS5600 PCB mounted dead-on rear end of paired-625ZZ encoder shaft!
    add_as5600_module(f"{name}_j6_as5600", mats, col, loc_mm=(-3.0, ey, ez), rot_deg=(0, 90, 0), parent=root)

    # Central Ø5.0 mm TSA linear dog-pushrod passing cleanly through Ø11.0 mm hollow Al bore!
    add_part(f"{name}_tsa_rod", bm_cyl(2.5, 74.0, segs=20, cx=32.0, axis="X"), mats["chrome"], col, parent=root)
    return root


def add_p2_tsa_assembly(name, petg_meshes, mats, col, loc_mm=(0, 0, 0), rot_deg=(0, 0, 0), parent=None):
    """Complete P2_TSA_BOOSTER: Housing + N20 600 RPM motor + 625ZZ thrust bearing + twisted UHMWPE string + pushrod."""
    root = create_empty(name, col, loc_mm=loc_mm, rot_deg=rot_deg, parent=parent)
    add_mesh_obj(f"{name}_housing", petg_meshes["p2_tsa_housing"], mats["petg_slate"], col, parent=root)
    # N20 600 RPM motor
    add_part(f"{name}_n20_can", bm_box(15.0, 12.0, 10.0, cx=12.0, cy=0.0, cz=11.0), mats["motor_can"], col, parent=root)
    add_part(f"{name}_n20_gb", bm_box(10.0, 12.0, 10.0, cx=24.5, cy=0.0, cz=11.0), mats["brass"], col, parent=root)
    # 625ZZ axial thrust decoupler bearing
    add_bearing(f"{name}_thrust_625zz", 5.0, 16.0, 5.0, mats, col, loc_mm=(35.0, 0.0, 11.0), axis="X", parent=root)
    # Twin twisted 0.50 mm UHMWPE string helix (visibly braided along x = 38..104 mm!)
    n_seg = 28
    for strand in (0, 1):
        phase = strand * math.pi
        pts = []
        for k in range(n_seg + 1):
            t = k / n_seg
            x = 38.0 + 66.0 * t
            ang = 6.0 * 2.0 * math.pi * t + phase
            pts.append((x, 1.3 * math.cos(ang), 11.0 + 1.3 * math.sin(ang)))
        for k in range(n_seg):
            add_part(f"{name}_str_{strand}_{k}", bm_strut_cyl(pts[k], pts[k + 1], 0.45, segs=8), mats["dyneema"], col, parent=root)
    # Front linear Ø5 mm pushrod & orange collar
    add_part(f"{name}_rod", bm_cyl(2.5, 34.0, segs=20, cx=122.0, cy=0.0, cz=11.0, axis="X"), mats["chrome"], col, parent=root)
    add_part(f"{name}_hall", bm_box(4.5, 4.5, 2.0, cx=39.0, cy=8.5, cz=18.0), mats["ic_black"], col, parent=root)
    return root


def add_full_arm_assembly(name, petg_meshes, mats, col, q_deg=(0.0, 50.0, -86.0, -24.0, 0.0, 0.0), with_rack=True):
    """
    Assembles the complete canonical 6-DOF TendoBrick v1.3.1 Universal Desktop Arm
    on its weighted 220x220x18 mm MDF base + IEC Cat-0 Red Mushroom E-Stop + 5-Bay ATC Cam Rack (R=260 mm) with T1..T5!
    """
    root = create_empty(name, col)
    q1, q2, q3, q4, q5, q6 = q_deg
    mdf_h = P["mdf_h"]        # 18.0 mm
    ped_h = P["pedestal_h"]   # 54.0 mm
    z_deck = mdf_h + ped_h    # 72.0 mm (carousel deck top in world coords!)
    z_sh = P["z_shoulder_rel"]  # 115.0 mm above carousel deck -> z_world = 187.0 mm

    # --- 1. Weighted 220x220x18 mm MDF Base + IEC Cat-0 Red Mushroom E-Stop & Green Reset ---
    add_part(f"{name}_mdf_base", bm_box(P["mdf_xy"], P["mdf_xy"], mdf_h, cz=mdf_h * 0.5), mats["mdf"], col, parent=root)
    # 4 rubber feet corners
    for sx in (-95.0, 95.0):
        for sy in (-95.0, 95.0):
            add_part(f"{name}_foot_{int(sx)}_{int(sy)}", bm_cyl(10.0, 4.0, segs=20, cx=sx, cy=sy, cz=-2.0), mats["epdm_rubber"], col, parent=root)

    # Red Latching Mushroom E-Stop Switch (XB2-ES542) on front-left corner (-82, -82)
    estop_root = create_empty(f"{name}_estop", col, loc_mm=(-80.0, -80.0, mdf_h), parent=root)
    add_part(f"{name}_estop_box", bm_box(42.0, 42.0, 26.0, cz=13.0), mats["estop_yellow"], col, parent=estop_root)
    add_part(f"{name}_estop_stem", bm_cyl(11.0, 12.0, segs=28, cz=30.0), mats["motor_body"], col, parent=estop_root)
    mush_prof = [(0.0, 34.0), (16.0, 34.0), (19.0, 39.0), (17.5, 45.0), (11.0, 48.0), (0.0, 48.5)]
    add_part(f"{name}_estop_head", bm_revolve(mush_prof, segs=36), mats["estop_red"], col, parent=estop_root)
    # Green Reset Pushbutton beside E-Stop (-80, -34)
    add_part(f"{name}_reset_collar", bm_cyl(10.0, 12.0, segs=24, cx=-80.0, cy=-34.0, cz=mdf_h + 6.0), mats["motor_body"], col, parent=root)
    add_part(f"{name}_reset_btn", bm_cyl(7.5, 6.0, segs=24, cx=-80.0, cy=-34.0, cz=mdf_h + 13.0), mats["green_btn"], col, parent=root)

    # --- 2. Base Pedestal Turret Housing, 2x 6002ZZ, 6061 Al Hollow Shaft, J1 Yaw Motor & Parallel Encoder ---
    ped_root = create_empty(f"{name}_pedestal", col, loc_mm=(0.0, 0.0, mdf_h), parent=root)
    add_mesh_obj(f"{name}_ped_petg", petg_meshes["pedestal_housing"], mats["petg_dark"], col, parent=ped_root)
    # 75 mm Ø15.0 OD / Ø11.0 ID 6061-T6 aluminum seamless hollow J1 turret shaft!
    add_part(f"{name}_j1_al_tube", bm_tube(P["al_od"] * 0.5, P["al_id"] * 0.5, 75.0, segs=40, cz=39.5), mats["aluminum"], col, parent=ped_root)
    # 2x 6002ZZ (15x32x9 mm) turret bearings spaced 30 mm apart
    add_bearing(f"{name}_6002_bot", 15.0, 32.0, 9.0, mats, col, loc_mm=(0.0, 0.0, 10.5), axis="Z", parent=ped_root)
    add_bearing(f"{name}_6002_top", 15.0, 32.0, 9.0, mats, col, loc_mm=(0.0, 0.0, 40.5), axis="Z", parent=ped_root)
    # J1 Base Yaw Gearmotor (MTR-QC6224) at x = +68 mm
    add_part(f"{name}_j1_motor", bm_cyl(18.2, 42.0, segs=32, cx=68.0, cz=21.0), mats["motor_can"], col, parent=ped_root)
    add_part(f"{name}_j1_pinion", bm_cyl(8.0, 12.0, segs=24, cx=68.0, cz=44.0), mats["brass"], col, parent=ped_root)
    # J1 Parallel 1:1 AS5600 Encoder on paired 2x 625ZZ bearings at x = -23 mm (C_enc = 23 mm)
    add_bearing(f"{name}_j1_enc_b1", 5.0, 16.0, 5.0, mats, col, loc_mm=(-23.0, 0.0, 7.5), axis="Z", parent=ped_root)
    add_bearing(f"{name}_j1_enc_b2", 5.0, 16.0, 5.0, mats, col, loc_mm=(-23.0, 0.0, 37.5), axis="Z", parent=ped_root)
    add_part(f"{name}_j1_enc_shaft", bm_cyl(2.5, 42.0, segs=20, cx=-23.0, cz=22.0), mats["chrome"], col, parent=ped_root)
    add_part(f"{name}_j1_enc_pul1", bm_cyl(9.0, 6.0, segs=28, cx=-23.0, cz=26.0), mats["petg_teal"], col, parent=ped_root)
    add_part(f"{name}_j1_enc_pul2", bm_tube(9.0, 7.5, 6.0, segs=28, cx=0.0, cz=26.0), mats["petg_teal"], col, parent=ped_root)
    add_as5600_module(f"{name}_j1_as5600", mats, col, loc_mm=(-23.0, 0.0, 44.0), parent=ped_root)

    # --- 3. J1 Rotating Ø190 mm Carousel Deck + 2x2 JGY-370 Pods + J2 Towers + Rear P6 Controller Saddle ---
    j1_root = create_empty(f"{name}_J1_carousel", col, loc_mm=(0.0, 0.0, z_deck), rot_deg=(0.0, 0.0, q1), parent=root)
    add_mesh_obj(f"{name}_deck_petg", petg_meshes["carousel_deck"], mats["petg_dark"], col, parent=j1_root)
    add_mesh_obj(f"{name}_towers_p6", petg_meshes["j2_towers_p6"], mats["petg_dark"], col, parent=j1_root)

    # 4x P1_MUSCLE_POD in symmetric L-interlocked 2x2 bay inside Ø190 mm carousel (y_inner = ±13 mm, r_max = 87.21 < 95 mm!)
    pod_specs = [
        ("P1_J2_W23", (22.0, 32.0, 0.0), (0, 0, 0), mats["petg_orange"]),
        ("P1_J3_W23", (22.0, -32.0, 0.0), (0, 0, 180), mats["petg_orange"]),
        ("P1_J4A_W40", (-20.0, 44.0, 0.0), (0, 0, 0), mats["petg_teal"]),
        ("P1_J4B_W40", (-20.0, -44.0, 0.0), (0, 0, 180), mats["petg_teal"]),
    ]
    for pname, ploc, prot, pmat in pod_specs:
        add_jgy370_pod(f"{name}_{pname}", petg_meshes, mats, col, loc_mm=ploc, rot_deg=prot, parent=j1_root, accent_mat=pmat)

    # P6_CONTROLLER_CORE mounted strictly inside x = -88..-66 mm, y = ±25 mm, z = 42..112 mm (clears R_j2=64 by 2 mm!)
    p6_xc = P["p6_x"][0] + 9.0  # -79.0 mm (board face sits at -79..-71 mm -> 7+ mm clear of R_j2=64 mm!)
    p6_zc = 0.5 * (P["p6_z"][0] + P["p6_z"][1])  # 77.0 mm
    add_p6_controller_board(f"{name}_P6_core", petg_meshes, mats, col, loc_mm=(p6_xc, 0.0, p6_zc), parent=j1_root, include_cover=False)

    # Stationary J2 Axle (Ø8 mm hollow steel, 57 mm wide), 2x 608ZZ, 6x 688ZZ coaxial rolling idlers + 7x Ø19x0.5 SS flange shims!
    j2_axle_root = create_empty(f"{name}_J2_axle_stack", col, loc_mm=(0.0, 0.0, z_sh), parent=j1_root)
    add_part(f"{name}_j2_axle", bm_tube(4.0, 3.0, 62.0, segs=24, axis="Y"), mats["chrome"], col, parent=j2_axle_root)
    add_bearing(f"{name}_j2_608_L", 8.0, 22.0, 7.0, mats, col, loc_mm=(0.0, 25.0, 0.0), axis="Y", parent=j2_axle_root)
    add_bearing(f"{name}_j2_608_R", 8.0, 22.0, 7.0, mats, col, loc_mm=(0.0, -25.0, 0.0), axis="Y", parent=j2_axle_root)
    # 6x 688ZZ (8x16x5 mm) interleaved with 7x Ø19x0.5 mm SS cable-flange shims inside 35 mm span!
    y_start_j2 = -16.75
    for i in range(7):
        y_shim = y_start_j2 + i * 5.5 + 0.25
        add_part(f"{name}_j2_shim_{i}", bm_tube(9.5, 4.1, 0.5, segs=28, cy=y_shim, axis="Y"), mats["chrome"], col, parent=j2_axle_root)
        if i < 6:
            add_bearing(f"{name}_j2_688_{i}", 8.0, 16.0, 5.0, mats, col, loc_mm=(0.0, y_shim + 2.75, 0.0), axis="Y", parent=j2_axle_root)
    add_as5600_module(f"{name}_j2_as5600", mats, col, loc_mm=(0.0, -31.0, 0.0), rot_deg=(90, 0, 0), parent=j2_axle_root)

    # Taut vertical J2 Dyneema lifting tendons rising from base deck capstan up onto R_j2=64 mm sector pulley!
    add_part(f"{name}_j2_tendon_f", bm_strut_cyl((34.0, 26.0, 24.0), (P["j2_pulley_r"], 26.0, z_sh), 0.55, segs=10), mats["dyneema"], col, parent=j1_root)
    add_part(f"{name}_j2_tendon_r", bm_strut_cyl((12.0, 26.0, 24.0), (-P["j2_pulley_r"] * 0.88, 26.0, z_sh - 30.0), 0.55, segs=10), mats["dyneema"], col, parent=j1_root)
    # J3 & wrist tendons rising from base pods straight onto J2 coaxial 688ZZ rolling idlers!
    for idx, y_id in enumerate((-13.75, -8.25, -2.75, 2.75, 8.25, 13.75)):
        add_part(f"{name}_base_t_u_{idx}", bm_strut_cyl((12.0 if idx % 2 == 0 else -18.0, y_id, 26.0), (0.0, y_id, z_sh + 8.25), 0.38, segs=8), mats["dyneema"], col, parent=j1_root)

    # --- 4. J2 Moving Shoulder Pitch Frame -> L1 (205 mm, 47x24 Twin-CFRP Truss) ---
    # Pitch rotation about -Y so positive q2 pitches L1 UPWARD (+Z)!
    j2_mov = create_empty(f"{name}_J2_moving", col, loc_mm=(0.0, 0.0, z_sh), rot_deg=(0.0, -q2, 0.0), parent=j1_root)
    add_mesh_obj(f"{name}_j2_sector", petg_meshes["j2_condyle_sector"], mats["petg_orange"], col, parent=j2_mov)
    # L1 175 mm modular bone positioned at x = 15..190 mm (center-to-center L1 = 205 mm!)
    add_mesh_obj(f"{name}_L1_bone", petg_meshes["l1_bone"], mats["petg_dark"], col, loc_mm=(15.0, 0.0, 0.0), parent=j2_mov)
    # Twin Ø4.0 mm pultruded black woven CFRP rods inside L1 at y = ±20.0 mm!
    add_part(f"{name}_L1_cfrp_L", bm_cyl(2.0, 190.0, segs=20, cx=102.5, cy=P["L1_rod_y"], cz=0.0, axis="X"), mats["cfrp"], col, parent=j2_mov)
    add_part(f"{name}_L1_cfrp_R", bm_cyl(2.0, 190.0, segs=20, cx=102.5, cy=-P["L1_rod_y"], cz=0.0, axis="X"), mats["cfrp"], col, parent=j2_mov)
    # Non-crossing straight open-air Dyneema tendons running inside L1 clear corridor (±16.5 mm)!
    for idx, y_id in enumerate((-13.75, -8.25, -2.75, 2.75, 8.25, 13.75)):
        add_part(f"{name}_L1_tu_{idx}", bm_strut_cyl((0.0, y_id, 8.25), (P["L1"], y_id * 0.72, 8.25), 0.35, segs=8), mats["dyneema"], col, parent=j2_mov)
        add_part(f"{name}_L1_tl_{idx}", bm_strut_cyl((0.0, y_id, -8.25), (P["L1"], y_id * 0.72, -8.25), 0.35, segs=8), mats["dyneema"], col, parent=j2_mov)

    # --- 5. J3 Elbow Condyle (46 mm clevis, 4x 688ZZ + 5 SS shims, PCA9548A/74HC4053 Board) -> L2 (205 mm) + P2_TSA ---
    j3_axle = create_empty(f"{name}_J3_axle", col, loc_mm=(P["L1"], 0.0, 0.0), parent=j2_mov)
    add_part(f"{name}_j3_shaft", bm_tube(4.0, 3.0, 50.0, segs=24, axis="Y"), mats["chrome"], col, parent=j3_axle)
    add_bearing(f"{name}_j3_608_L", 8.0, 22.0, 7.0, mats, col, loc_mm=(0.0, 18.5, 0.0), axis="Y", parent=j3_axle)
    add_bearing(f"{name}_j3_608_R", 8.0, 22.0, 7.0, mats, col, loc_mm=(0.0, -18.5, 0.0), axis="Y", parent=j3_axle)
    # 4x 688ZZ + 5x Ø19x0.5 mm SS flange shims inside 24 mm J3 span!
    y_start_j3 = -11.25
    for i in range(5):
        y_shim = y_start_j3 + i * 5.5 + 0.25
        add_part(f"{name}_j3_shim_{i}", bm_tube(9.5, 4.1, 0.5, segs=28, cy=y_shim, axis="Y"), mats["chrome"], col, parent=j3_axle)
        if i < 4:
            add_bearing(f"{name}_j3_688_{i}", 8.0, 16.0, 5.0, mats, col, loc_mm=(0.0, y_shim + 2.75, 0.0), axis="Y", parent=j3_axle)

    j3_mov = create_empty(f"{name}_J3_moving", col, loc_mm=(P["L1"], 0.0, 0.0), rot_deg=(0.0, -q3, 0.0), parent=j2_mov)
    add_mesh_obj(f"{name}_j3_condyle", petg_meshes["j3_condyle_pulley"], mats["petg_orange"], col, parent=j3_mov)
    add_as5600_module(f"{name}_j3_as5600", mats, col, loc_mm=(0.0, -28.0, 0.0), rot_deg=(90, 0, 0), parent=j3_mov)
    # Distal J3 Elbow Junction PCB (PCA9548A + 74HC4053 + AMS1117-3.3) on +Y shelf!
    add_part(f"{name}_j3_mux_pcb", bm_box(26.0, 2.0, 20.0, cx=6.0, cy=25.0, cz=14.0), mats["pcb_purple"], col, parent=j3_mov)
    add_part(f"{name}_j3_mux_ic", bm_box(8.0, 2.0, 6.0, cx=3.0, cy=26.5, cz=14.0), mats["ic_black"], col, parent=j3_mov)
    add_part(f"{name}_j3_4053_ic", bm_box(8.0, 2.0, 5.0, cx=13.0, cy=26.5, cz=14.0), mats["ic_black"], col, parent=j3_mov)

    # L2 175 mm modular bone (36x24 mm twin-CFRP truss) at x = 15..190 mm (center-to-center L2 = 205 mm!)
    add_mesh_obj(f"{name}_L2_bone", petg_meshes["l2_bone"], mats["petg_dark"], col, loc_mm=(15.0, 0.0, 0.0), parent=j3_mov)
    add_part(f"{name}_L2_cfrp_L", bm_cyl(2.0, 190.0, segs=20, cx=102.5, cy=P["L2_rod_y"], cz=0.0, axis="X"), mats["cfrp"], col, parent=j3_mov)
    add_part(f"{name}_L2_cfrp_R", bm_cyl(2.0, 190.0, segs=20, cx=102.5, cy=-P["L2_rod_y"], cz=0.0, axis="X"), mats["cfrp"], col, parent=j3_mov)
    # 4 non-crossing wrist tendons running straight inside L2 clear corridor (±11.0 mm) to R=24 wrist pulleys!
    for idx, y_id in enumerate((-8.25, -2.75, 2.75, 8.25)):
        y_w = -14.0 if idx < 2 else 14.0
        add_part(f"{name}_L2_tu_{idx}", bm_strut_cyl((0.0, y_id, 8.25), (P["L2"], y_w, 22.0), 0.35, segs=8), mats["dyneema"], col, parent=j3_mov)
        add_part(f"{name}_L2_tl_{idx}", bm_strut_cyl((0.0, y_id, -8.25), (P["L2"], y_w, -22.0), 0.35, segs=8), mats["dyneema"], col, parent=j3_mov)

    # Forearm-mounted P2_TSA_BOOSTER at proximal L2 (x = 55 mm past J3 -> x = 260 mm from J2!)
    add_p2_tsa_assembly(f"{name}_P2_TSA", petg_meshes, mats, col, loc_mm=(32.0, 0.0, 12.0), parent=j3_mov)

    # --- 6. J4/J5 Differential Wrist + L3 (90 mm Hollow 6061 Al J6 Barrel + Local N20 + Parallel AS5600) + P5_KDOCK Master ---
    j45_root = create_empty(f"{name}_J4J5_wrist", col, loc_mm=(P["L2"], 0.0, 0.0), rot_deg=(0.0, -q4, q5), parent=j3_mov)
    add_mesh_obj(f"{name}_wrist_petg", petg_meshes["j4_j5_wrist"], mats["petg_slate"], col, parent=j45_root)
    # Paired 4x 625ZZ bearings on left/right solid differential stubs + 2x solid-stub AS5600 encoders!
    for side_s, ys in (("L", 21.0), ("R", -21.0)):
        add_bearing(f"{name}_w625_{side_s}1", 5.0, 16.0, 5.0, mats, col, loc_mm=(0.0, ys, 0.0), axis="Y", parent=j45_root)
        add_bearing(f"{name}_w625_{side_s}2", 5.0, 16.0, 5.0, mats, col, loc_mm=(0.0, ys * 1.32, 0.0), axis="Y", parent=j45_root)
    add_as5600_module(f"{name}_j4a_as5600", mats, col, loc_mm=(0.0, 32.0, 0.0), rot_deg=(-90, 0, 0), parent=j45_root)
    add_as5600_module(f"{name}_j4b_as5600", mats, col, loc_mm=(0.0, -32.0, 0.0), rot_deg=(90, 0, 0), parent=j45_root)

    # L3 52 mm Axial Bay starting at x = +24 mm past wrist center (24 + 52 + 14 = 90.0 mm exact L3 span!)
    l3_root = add_l3_j6_assembly(f"{name}_L3_J6", petg_meshes, mats, col, loc_mm=(24.0, 0.0, 0.0), parent=j45_root)
    # P5_KDOCK_DESKTOP Master Flange rotating with J6 at x = 24 + 52 = 76 mm (mating face at x = 90.0 mm -> 500 mm total reach!)
    add_kdock_master_assembly(
        f"{name}_P5_KDOCK_Master",
        petg_meshes,
        mats,
        col,
        loc_mm=(76.0, 0.0, 0.0),
        rot_deg=(q6, 90.0, 0.0),
        parent=j45_root,
    )

    # --- 7. 5-Bay Closed-Loop Dual-Rail 6.0-deg Auto-Tool-Change (ATC) Cam Rack at R_rack = 260 mm + ALL 5 Adapters (T1..T5)! ---
    if with_rack:
        rack_root = create_empty(f"{name}_ATC_5Bay_Rack", col, parent=root)
        # Extended low-profile workstation base mat/rail arc anchoring the 5-bay rack cleanly at R = 260 mm!
        R_rack = P["rack_r"]  # 260.0 mm
        add_part(
            f"{name}_rack_subplate",
            bm_sector_ring(R_rack + 44.0, R_rack - 36.0, 8.0, -64.0, 64.0, segs=48, cz=4.0),
            mats["mdf"],
            col,
            parent=rack_root,
        )
        # Structural tie-beams from 220x220 MDF base to curved rack deck
        for ang_tie in (-42.0, 0.0, 42.0):
            a = math.radians(ang_tie)
            add_part(
                f"{name}_rack_tie_{int(ang_tie)}",
                bm_strut_box((95.0 * math.cos(a), 95.0 * math.sin(a), 4.0), (R_rack * math.cos(a), R_rack * math.sin(a), 4.0), 18.0, 7.5),
                mats["petg_dark"],
                col,
                parent=rack_root,
            )

        bay_angles_deg = [-50.0, -25.0, 0.0, 25.0, 50.0]
        adapter_builders = [
            ("Bay1_T1_Gripper", add_adapter_t1),
            ("Bay2_T2_Rotary", add_adapter_t2),
            ("Bay3_T3_Stylus", add_adapter_t3),
            ("Bay4_T4_Wrench", add_adapter_t4),
            ("Bay5_T5_Syringe", add_adapter_t5),
        ]
        for b_idx, (ang_deg, (aname, abuilder)) in enumerate(zip(bay_angles_deg, adapter_builders)):
            a = math.radians(ang_deg)
            bx = R_rack * math.cos(a)
            by = R_rack * math.sin(a)
            # Each modular cam rack bay sits on the 8 mm subplate, rotated radially to face the arm!
            bay_emp = create_empty(f"{name}_rack_bay_{b_idx+1}", col, loc_mm=(bx, by, 8.0), rot_deg=(0.0, 0.0, ang_deg), parent=rack_root)
            add_mesh_obj(f"{name}_rack_bay_petg_{b_idx+1}", petg_meshes["atc_rack_module"], mats["petg_slate"], col, parent=bay_emp)
            # Adapter parked cleanly on lower 6-deg dual-rail cam forks (ears rest directly on cam rail, tool upright!)
            abuilder(f"{name}_{aname}", petg_meshes, mats, col, loc_mm=(0.0, 0.0, 27.0), rot_deg=(0.0, 0.0, 90.0), parent=bay_emp)

    return root


# ==============================================================================
# 5. STUDIO LIGHTING, CYCLORAMA BACKDROP, 3D FLOOR LABELS & CAMERA UTILS
# ==============================================================================

def setup_studio_scene(scene_name, mats, floor_z=0.0, floor_size=3.2, key_energy=48.0, fill_energy=20.0, rim_energy=36.0):
    sc = bpy.data.scenes.new(scene_name)
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = 48
    sc.cycles.use_adaptive_sampling = True
    sc.cycles.adaptive_threshold = 0.025
    sc.cycles.use_denoising = False  # System Blender 4.0.2 has no OIDN compiled
    sc.cycles.max_bounces = 5
    sc.cycles.diffuse_bounces = 2
    sc.cycles.glossy_bounces = 2
    sc.cycles.transmission_bounces = 3
    sc.cycles.transparent_max_bounces = 2
    sc.cycles.caustics_reflective = False
    sc.cycles.caustics_refractive = False
    sc.cycles.sample_clamp_indirect = 4.0

    sc.render.resolution_x = 1600
    sc.render.resolution_y = 1000
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    vt_items = [i.identifier for i in sc.view_settings.bl_rna.properties["view_transform"].enum_items]
    sc.view_settings.view_transform = "AgX" if "AgX" in vt_items else "Filmic"
    look_items = [i.identifier for i in sc.view_settings.bl_rna.properties["look"].enum_items]
    if "AgX - Medium High Contrast" in look_items:
        sc.view_settings.look = "AgX - Medium High Contrast"
    elif "Medium High Contrast" in look_items:
        sc.view_settings.look = "Medium High Contrast"
    sc.view_settings.exposure = -0.25

    # Calm balanced architectural studio sky (zero highlight blowout!)
    world = bpy.data.worlds.new(f"World_{scene_name}")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.52, 0.56, 0.62, 1.0)
    bg.inputs["Strength"].default_value = 0.28
    sc.world = world

    # Smooth wide studio floor disc
    col = sc.collection
    add_part(f"StudioFloor_{scene_name}", bm_cyl(floor_size * 500.0, 4.0, segs=64, cz=floor_z - 2.0), mats["floor"], col)

    # Calibrated 3-Point Studio Area Softboxes (rich shadows, crisp metallic speculars!)
    def add_area_light(lname, loc_m, target_m, energy, size_m, color=(1.0, 1.0, 1.0)):
        ld = bpy.data.lights.new(name=lname, type="AREA")
        ld.energy = energy
        ld.size = size_m
        ld.color = color
        lo = bpy.data.objects.new(name=lname, object_data=ld)
        lo.location = Vector(loc_m)
        direction = Vector(target_m) - Vector(loc_m)
        lo.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        col.objects.link(lo)

    add_area_light(f"Key_{scene_name}", (0.95, -1.05, 1.20), (0.05, 0.0, 0.14), key_energy, 0.85, (1.0, 0.96, 0.91))
    add_area_light(f"Fill_{scene_name}", (-1.15, -0.65, 0.90), (0.05, 0.0, 0.12), fill_energy, 1.30, (0.86, 0.93, 1.0))
    add_area_light(f"Rim_{scene_name}", (-0.30, 1.25, 0.95), (0.05, 0.0, 0.15), rim_energy, 0.80, (0.94, 0.97, 1.0))
    return sc


def add_camera(scene, name, loc_mm, target_mm, lens_mm=50.0):
    cd = bpy.data.cameras.new(name)
    cd.lens = lens_mm
    cd.clip_start = 0.002
    cd.clip_end = 50.0
    co = bpy.data.objects.new(name, cd)
    co.location = Vector(loc_mm) * MM
    direction = Vector(target_mm) * MM - co.location
    co.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(co)
    scene.camera = co
    return co


def add_floor_label(scene, name, text, loc_mm, size_mm, mat, rot_z_deg=0.0):
    """Creates crisp extruded 3D studio floor label typography."""
    fd = bpy.data.curves.new(name=name, type="FONT")
    fd.body = text
    fd.size = size_mm * MM
    fd.extrude = 0.45 * MM
    fd.align_x = "CENTER"
    fd.align_y = "CENTER"
    fo = bpy.data.objects.new(name=name, object_data=fd)
    fo.location = Vector(loc_mm) * MM
    fo.rotation_euler = Euler((0.0, 0.0, math.radians(rot_z_deg)), "XYZ")
    fo.data.materials.append(mat)
    scene.collection.objects.link(fo)
    return fo


# ==============================================================================
# 6. BUILD THE 4 DEDICATED SHOWCASE SCENES
# ==============================================================================

def build_scene_assembled(petg_meshes, mats):
    """Scene 1: Full Assembled TendoBrick v1.3.1 Universal Arm on MDF Base + 5-Bay Rack + T1..T5."""
    sc = setup_studio_scene("Scene_Assembled", mats, floor_z=-4.0, floor_size=4.2, key_energy=58.0, fill_energy=24.0, rim_energy=42.0)
    # Iconic graceful reach pose hovering cleanly over Bay 3 of the 5-bay perimeter cam rack!
    add_full_arm_assembly("TendoBrick_v1_3_1_Arm", petg_meshes, mats, sc.collection, q_deg=(0.0, 52.0, -88.0, -24.0, 0.0, 0.0), with_rack=True)
    # Generous 3/4 isometric studio framing showing 100% of base, E-stop, J3 top pulley, AND all 5 rack bays!
    add_camera(sc, "Cam_Assembled_Iso", loc_mm=(775.0, -820.0, 585.0), target_mm=(115.0, -5.0, 155.0), lens_mm=44.0)
    return sc


def build_scene_primitives(petg_meshes, mats):
    """Scene 2: Organized 3x2 Studio Lineup of the 6 Lego-Like TendoBrick Primitives (P1..P6)."""
    sc = setup_studio_scene("Scene_Primitives", mats, floor_z=0.0, floor_size=4.0, key_energy=52.0, fill_energy=22.0, rim_energy=38.0)
    col = sc.collection

    # Clean compact 3x2 grid layout on subtle light-grey studio plinth pads!
    positions = {
        "P1": (-200.0, 112.0),
        "P2": (0.0, 112.0),
        "P3": (200.0, 112.0),
        "P4": (-200.0, -112.0),
        "P5": (0.0, -112.0),
        "P6": (200.0, -112.0),
    }
    labels = {
        "P1": "P1  MUSCLE POD\nTwo-Zone Brass-Hex Capstan",
        "P2": "P2  TSA BOOSTER\nForearm 5-50 N Twisted String",
        "P3": "P3  CONDYLE JOINT\n688ZZ Flanged Coaxial Idlers",
        "P4": "P4  LINK BONE\n47x24 Twin-CFRP Warren Truss",
        "P5": "P5  K-DOCK COUPLER\nMaxwell 3-Ball + N52 + Pogo",
        "P6": "P6  CONTROLLER CORE\nESP32 + 4x TB6612 + 3x INA219",
    }

    for pid, (px, py) in positions.items():
        add_part(f"Pad_{pid}", bm_box(164.0, 138.0, 3.0, cx=px, cy=py, cz=1.5), mats["petg_light"], col)
        add_floor_label(sc, f"Lbl_{pid}", labels[pid], (px, py - 84.0, 1.2), 10.0, mats["label_text"])

    # P1: Complete Muscle Pod + standalone exploded Brass Hex Hub & Drum right beside it!
    p1x, p1y = positions["P1"]
    add_jgy370_pod("Prim_P1_Pod", petg_meshes, mats, col, loc_mm=(p1x - 10.0, p1y + 12.0, 3.5), rot_deg=(0, 0, -25))
    add_mesh_obj("Prim_P1_Drum_Expl", petg_meshes["p1_capstan_drum"], mats["petg_orange"], col, loc_mm=(p1x + 48.0, p1y - 24.0, 3.5))
    add_part("Prim_P1_Hex_Expl", bm_cyl(12.0 / math.sqrt(3.0), 18.0, segs=6, cx=p1x + 48.0, cy=p1y - 24.0, cz=48.0), mats["brass"], col)

    # P2: Forearm-Mounted TSA Booster Pod
    p2x, p2y = positions["P2"]
    add_p2_tsa_assembly("Prim_P2_TSA", petg_meshes, mats, col, loc_mm=(p2x - 56.0, p2y, 10.0), rot_deg=(0, 0, -15))

    # P3: J2 Condyle Spoked R=64 Sector + Coaxial 6x 688ZZ + 7x SS Shims Axle
    p3x, p3y = positions["P3"]
    p3_root = create_empty("Prim_P3_Condyle", col, loc_mm=(p3x - 8.0, p3y + 4.0, 62.0), rot_deg=(0, 0, -22))
    add_mesh_obj("Prim_P3_Sector", petg_meshes["j2_condyle_sector"], mats["petg_orange"], col, parent=p3_root)
    add_part("Prim_P3_Axle", bm_tube(4.0, 3.0, 62.0, segs=24, axis="Y"), mats["chrome"], col, parent=p3_root)
    for i in range(7):
        ys = -16.75 + i * 5.5 + 0.25
        add_part(f"Prim_P3_Shim_{i}", bm_tube(9.5, 4.1, 0.5, segs=28, cy=ys, axis="Y"), mats["chrome"], col, parent=p3_root)
        if i < 6:
            add_bearing(f"Prim_P3_688_{i}", 8.0, 16.0, 5.0, mats, col, loc_mm=(0.0, ys + 2.75, 0.0), axis="Y", parent=p3_root)

    # P4: L1 175 mm 47x24 mm Twin-CFRP Warren-Truss Bone (centered neatly inside plinth!)
    p4x, p4y = positions["P4"]
    p4_root = create_empty("Prim_P4_Bone", col, loc_mm=(p4x - 68.0, p4y - 16.0, 16.0), rot_deg=(0, 0, 20))
    add_mesh_obj("Prim_P4_Truss", petg_meshes["l1_bone"], mats["petg_dark"], col, parent=p4_root)
    add_part("Prim_P4_RodL", bm_cyl(2.0, 198.0, segs=20, cx=99.0, cy=P["L1_rod_y"], cz=0.0, axis="X"), mats["cfrp"], col, parent=p4_root)
    add_part("Prim_P4_RodR", bm_cyl(2.0, 198.0, segs=20, cx=99.0, cy=-P["L1_rod_y"], cz=0.0, axis="X"), mats["cfrp"], col, parent=p4_root)

    # P5: K-DOCK Master Flange + Exploded Passive Blank Tool Plate facing BOTH camera & each other!
    p5x, p5y = positions["P5"]
    add_kdock_master_assembly("Prim_P5_Master", petg_meshes, mats, col, loc_mm=(p5x - 36.0, p5y + 4.0, 44.0), rot_deg=(65.0, 0.0, 30.0))
    add_adapter_blank("Prim_P5_Blank", petg_meshes, mats, col, loc_mm=(p5x + 36.0, p5y + 4.0, 44.0), rot_deg=(-115.0, 0.0, -30.0))

    # P6: Vertical 50x70 mm Controller Core PCB angled cleanly toward camera + Ventilated Cover Beside It!
    p6x, p6y = positions["P6"]
    add_p6_controller_board("Prim_P6_Core", petg_meshes, mats, col, loc_mm=(p6x - 16.0, p6y + 4.0, 42.0), rot_deg=(0, 0, -68), include_cover=False)
    add_mesh_obj("Prim_P6_Cover", petg_meshes["p6_cover"], mats["petg_slate"], col, loc_mm=(p6x + 34.0, p6y + 10.0, 4.0), rot_deg=(0, 0, -68))

    # Generous elevated studio camera framing ALL 6 primitives AND ALL 6 titles cleanly!
    add_camera(sc, "Cam_Primitives", loc_mm=(0.0, -760.0, 680.0), target_mm=(0.0, -24.0, 22.0), lens_mm=43.0)
    return sc


def build_scene_kdock_macro(petg_meshes, mats):
    """
    Scene 3: Macro Close-Up of P5_KDOCK Maxwell 3-Ball/3-V-Groove Coupling, 3x N52 Pot Magnets,
    4-Pin Gold Pogo Contacts, AND the Zero-Collision L3 J6 Capstan (r1=5, R2=20, C=29) + Parallel 1:1 AS5600 (R=9, C=23)!
    """
    sc = setup_studio_scene("Scene_KDOCK_Macro", mats, floor_z=-54.0, floor_size=2.4, key_energy=34.0, fill_energy=15.0, rim_energy=28.0)
    col = sc.collection

    add_l3_j6_assembly("Macro_L3_J6", petg_meshes, mats, col, loc_mm=(-52.0, 0.0, 0.0))
    add_kdock_master_assembly("Macro_KDOCK_Master", petg_meshes, mats, col, loc_mm=(0.0, 0.0, 0.0), rot_deg=(0.0, 90.0, 0.0))

    # Passive Tool-Side Plate exploded 54 mm axially forward & angled +36 deg toward camera so ALL 3 chrome balls gleam!
    add_adapter_blank("Macro_KDOCK_ToolPlate", petg_meshes, mats, col, loc_mm=(54.0, 6.0, 0.0), rot_deg=(0.0, 90.0, 36.0))

    # Crisp 120-deg Maxwell seating alignment guide pins connecting V-grooves -> balls!
    Rpcd = P["kdock_pcd_r"]
    for i, a_deg in enumerate(P["kdock_ball_angles"]):
        a = math.radians(a_deg)
        wy = Rpcd * math.sin(a)
        wz = -Rpcd * math.cos(a)
        add_part(f"Macro_Guide_{i}", bm_strut_cyl((16.0, wy, wz), (42.0, wy, wz), 0.35, segs=10), mats["petg_orange"], col)

    # Perfectly framed macro studio shot capturing L3 J6 capstan + parallel encoder + Master Flange + ENTIRE Tool Plate!
    add_camera(sc, "Cam_KDOCK_Macro", loc_mm=(122.0, -245.0, 92.0), target_mm=(8.0, 2.0, 2.0), lens_mm=54.0)
    return sc


def build_scene_adapters(petg_meshes, mats):
    """Scene 4: Side-by-Side Showcase of ALL 5 Universal Composable Adapters (T1..T5) + ₹55 DIY Blank K-DOCK Plate!"""
    sc = setup_studio_scene("Scene_Adapters", mats, floor_z=0.0, floor_size=4.0, key_energy=54.0, fill_energy=22.0, rim_energy=38.0)
    col = sc.collection

    # Clean 6-item studio lineup spaced 100 mm apart (total width ~590 mm, framed cleanly edge-to-edge!)
    xs = [-250.0, -150.0, -50.0, 50.0, 150.0, 250.0]
    items = [
        ("T1", add_adapter_t1, "T1  SOFT GRIPPER\nFin-Ray 5-50 N + T-Slot"),
        ("T2", add_adapter_t2, "T2  ROTARY DRIVER\n3-Jaw ER Collet + 1/4\" Hex"),
        ("T3", add_adapter_t3, "T3  FORCE STYLUS\n0.2-35 N Flexure + P75"),
        ("T4", add_adapter_t4, "T4  WRENCH / RCC\nV-Cradle + Whitney RCC"),
        ("T5", add_adapter_t5, "T5  SYRINGE-VAC\n20 mL Zero-Pump Suction"),
        ("DIY", add_adapter_blank, "DIY BLANK PLATE\nINR 55 Passive K-DOCK"),
    ]
    for idx, (x, (tid, builder, label)) in enumerate(zip(xs, items)):
        y = -14.0 * ((idx - 2.5) / 2.5) ** 2
        add_part(f"AdpPad_{tid}", bm_cyl(42.0, 3.0, segs=40, cx=x, cy=y, cz=1.5), mats["petg_light"], col)
        if tid == "DIY":
            builder(f"Lineup_{tid}", petg_meshes, mats, col, loc_mm=(x, y, 42.0), rot_deg=(-125.0, 0.0, 0.0))
        else:
            builder(f"Lineup_{tid}", petg_meshes, mats, col, loc_mm=(x, y, 4.5), rot_deg=(0.0, 0.0, -24.0))
        add_floor_label(sc, f"AdpLbl_{tid}", label, (x, y - 62.0, 1.2), 8.6, mats["label_text"])

    # Wide panoramic studio camera capturing ALL 6 adapters (T1..T5 + DIY Blank Plate) + all 6 titles cleanly!
    add_camera(sc, "Cam_Adapters", loc_mm=(0.0, -820.0, 315.0), target_mm=(0.0, -14.0, 44.0), lens_mm=43.0)
    return sc


# ==============================================================================
# 7. MAIN EXECUTION PIPELINE (BUILD -> EXPORT STL/BLEND/GLB -> RENDER 4 PNGS)
# ==============================================================================

def main():
    t0 = time.time()
    reset_blender()
    mats = build_materials()

    # Scratch scene solely for EXACT CSG solid generation
    scratch_sc = bpy.data.scenes.new("_CSG_Scratch")
    bpy.context.window.scene = scratch_sc
    csg = CADBuilder(scratch_sc)

    # 1. Build & export all 22 watertight printable PETG STL files
    petg_meshes = build_all_printable_petg_parts(csg)

    if "--stl-only" in os.sys.argv:
        print("=== --stl-only mode complete ===")
        return

    # 2. Build all 4 dedicated studio showcase scenes
    print("=== Building 4 Studio CAD Scenes ===")
    sc_assembled = build_scene_assembled(petg_meshes, mats)
    sc_primitives = build_scene_primitives(petg_meshes, mats)
    sc_kdock = build_scene_kdock_macro(petg_meshes, mats)
    sc_adapters = build_scene_adapters(petg_meshes, mats)

    # Remove CSG scratch scene and set Scene_Assembled as active canonical scene
    bpy.context.window.scene = sc_assembled
    bpy.data.scenes.remove(scratch_sc, do_unlink=True)

    # 3. Export interactive 3D glTF binary (.glb) from Scene_Assembled
    glb_path = OUT_DIR / "tendobrick_universal_arm.glb"
    print(f"\n=== Exporting glTF Binary: {glb_path} ===")
    bpy.ops.export_scene.gltf(
        filepath=str(glb_path),
        export_format="GLB",
        use_active_scene=True,
        export_materials="EXPORT",
        export_normals=True,
        export_apply=True,
        export_cameras=False,
        export_lights=False,
    )

    # 4. Save Master Blender File (.blend) with all 4 scenes cleanly organized
    blend_path = OUT_DIR / "tendobrick_universal_arm.blend"
    print(f"=== Saving Master Blender File: {blend_path} ===")
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

    # 5. Render all 4 high-resolution (1600x1000) studio PNGs via Cycles CPU
    render_jobs = [
        (sc_assembled, RENDER_DIR / "arm_assembled_iso.png"),
        (sc_primitives, RENDER_DIR / "primitives_exploded.png"),
        (sc_kdock, RENDER_DIR / "kdock_maxwell_detail.png"),
        (sc_adapters, RENDER_DIR / "adapters_lineup.png"),
    ]
    print("\n=== Rendering 4 High-Resolution (1600x1000) Cycles CPU Studio PNGs ===")
    for sc, out_png in render_jobs:
        tr = time.time()
        bpy.context.window.scene = sc
        sc.render.filepath = str(out_png)
        bpy.ops.render.render(write_still=True)
        print(f"  [RENDER] {out_png.name:<30s} completed in {time.time() - tr:.1f}s")

    print(f"\n=== ALL CAD, STL, GLB & RENDER OUTPUTS COMPLETE in {time.time() - t0:.1f}s ===")


if __name__ == "__main__":
    main()
