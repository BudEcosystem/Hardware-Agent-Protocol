"""Screen the complete copper paths and the vendor clamp around the nominal 1401A jacket."""

import argparse
import json
import math
from pathlib import Path
import numpy as np
import layout
from wiring import wire_schedule

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"


def clamp_distance(directory, piece, shift):
    """Minimum radial rigid surface distance over the first 16 mm inside the hood.

    Clip crossing triangles at both ends of the axis interval before projecting.
    Assumes the working cable remains coaxial with the purchased 45° opening.
    """
    dtype = np.dtype([("normal", "<f4", 3), ("v", "<f4", (3, 3)), ("attribute", "<u2")])
    f = directory / f"hood-{piece:02}.stl"
    tri = np.fromfile(f, dtype=dtype, offset=84)["v"].astype(float)
    tri[:, :, 1] += shift
    tri -= np.array([-19.0, 0.0, -40.15])
    axial = (tri[:, :, 0] + tri[:, :, 2]) / math.sqrt(2)
    trans = (tri[:, :, 0] - tri[:, :, 2]) / math.sqrt(2)
    faces = np.stack((trans, tri[:, :, 1], axial), axis=2)
    low, high = faces.min(1), faces.max(1)
    near = (
        (high[:, 2] >= 0)
        & (low[:, 2] <= 16)
        & np.all(low[:, :2] < 7, axis=1)
        & np.all(high[:, :2] > -7, axis=1)
    )

    def clip(poly, sign, boundary):
        out = []
        for a, b in zip(poly, np.roll(poly, -1, axis=0)):
            p, q = sign * (a[2] - boundary), sign * (b[2] - boundary)
            if p >= 0:
                out.append(a)
            if p * q < 0:
                out.append((q * a - p * b) / (q - p))
        return np.asarray(out)

    best = 1e5
    for face in faces[near]:
        poly = clip(face, 1, 0)
        if len(poly) < 2:
            continue
        poly = clip(poly, -1, 16)
        if len(poly) < 2:
            continue
        p = poly[:, :2]
        q = np.roll(p, -1, axis=0)
        d = q - p
        det = p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0]
        if np.min(det) > 1e-12 or np.max(det) < -1e-12:
            best = 0
            break
        t = np.clip(
            -np.sum(p * d, axis=1) / np.maximum(np.sum(d * d, axis=1), 1e-20), 0, 1
        )
        best = min(best, float(np.linalg.norm(p + t[:, None] * d, axis=1).min()))
    return best


def run(cache):
    fit = json.loads((OUT / "registration.json").read_text())
    board = json.loads(
        (
            HERE.parents[1] / "electronics/axis-power/review/verification.json"
        ).read_text()
    )
    hk = board["operating_points"]["nominal_eFuse_current_A"]["LOG12"]
    vm = board["operating_points"]["nominal_eFuse_current_A"]["VM_FUSE"]
    ret = hk + vm
    assert ret < 0.5 and fit["aligned_field_contacts"] == 44
    dcr_ohm_m = 64.9 / 304.8
    wires = wire_schedule()
    ends = {r[2]: r[3] for r in wires if r[2]}
    # 90 mm procurement allowance for solder-cup dressing, entry, fan-in and
    # terminal ends. PCB traces, board connectors and distal pod contacts are separate.
    extra_mm = 90.0
    common = fit["assembled_free_span_mm"] + extra_mm
    paths = {}
    for n, br in fit["permanently_moulded_branches"].items():
        length = (br["exposed_centerline_mm"] + common) / 1000
        # DCR is typical at room temperature. 60 C is a sensitivity case;
        # a material temp coefficient is not a cable-harness current rating.
        wire_r = dcr_ohm_m * (1 + 0.00393 * (60.0 - 20.0)) * length
        r = wire_r + 0.010
        p = dict(
            length_with_allowance_m=length,
            installed_wire_nominal_at_20C_ohm=length * dcr_ohm_m,
            path_estimate_hot_with_one_HD44_contact_ohm=r,
            nets=[ends[q] for q in br["contact_numbers"]],
            nominal_differential_capacitance_pF=12.7 / 0.3048 * length,
        )
        if n.startswith("Focus limits"):
            p["loop_estimate_ohm"] = 2 * r
        else:
            p.update(
                shared_return_A=ret,
                HK_roundtrip_drop_V=(hk + ret) * r,
                motor_roundtrip_drop_V=(vm + ret) * r,
                dc_copper_loss_W=(vm**2 + hk**2 + ret**2) * wire_r,
            )
        paths[n] = p
    screws = [
        (0, "lower casting"),
        (1, "upper casting"),
        (3, "movable clamp"),
        (6, "clamp screw A"),
        (7, "clamp screw B"),
    ]
    distances = {
        name: clamp_distance(cache, i, -2.55 if i in (3, 6, 7) else 0.0)
        for i, name in screws
    }
    neutral = clamp_distance(cache, 3, 0.0)
    worst = layout.OD / 2 - min(distances.values())
    # The STEP and the serial number for each physical purchased part must agree.
    assert (
        neutral < 2.05
        and 0 < worst < 1.3
        and min(distances["clamp screw A"], distances["clamp screw B"]) > layout.OD / 2
    )
    data = dict(
        schema="triact.stand-lead-electrical/1",
        fit_native_sha256=fit["native_sha256"],
        bill={
            "cable": "Belden 1401A 25 pairs, 28 AWG 7/36 TC",
            "hood": "NorComp 959-025-030R121",
            "socket": "180-M44-203L001",
            "male": "180-M44-113R001",
        },
        electrical_assumptions=dict(
            cable_dcr_ohm_per_m_typ_20C=dcr_ohm_m,
            cable_hot_case_C=60,
            one_mated_contact_ohm=0.010,
            mutually_exclusive_motor_grant=True,
            each_axis_logic_A=hk,
            selected_axis_motor_A=vm,
            max_common_return_steady_A=ret,
            catalog_current_per_single_conductor_at_25C_A=0.5,
            free_span_mm=fit["assembled_free_span_mm"],
            added_termination_and_fanin_length_per_path_mm=extra_mm,
            nominal_baud=115200,
        ),
        paths=paths,
        minimum_single_blank_length_including_90mm_extras_m=max(
            p["length_with_allowance_m"] for p in paths.values()
        ),
        max_motor_drop_hot_scenario_V=max(
            p.get("motor_roundtrip_drop_V", 0) for p in paths.values()
        ),
        max_HK_drop_hot_scenario_V=max(
            p.get("HK_roundtrip_drop_V", 0) for p in paths.values()
        ),
        catalog_differential_impedance_ohms={"nominal": 122, "stated_tolerance": 31},
        clamp={
            "hood_rated_OD_mm": [4.8, 11.0],
            "nominal_cable_OD_mm": layout.OD,
            "nominal_jacket_wall_mm": 0.029 * 25.4,
            "clamp_screw_travel_from_vendor_STEP_mm": 2.55,
            "purchased_model_nominal_axis_to_rigid_surfaces_mm": distances,
            "factory_display_unadjusted_clamp_radius_mm": neutral,
            "max_overlap_if_jacket_remains_rigid_round_mm": worst,
            "bench_release": "open: fit actual jacket, adjust clamp, measure retention and section a sacrificial sample to inspect braid and inner insulation",
        },
        scope="Nominal conductor resistance and current limits, a hot-resistance scenario, published contact maximum and one continuous wire per pin. No physical temperature, tolerance, spring contact, shield termination, cable strain, cycle life or RS485 eye measurements.",
    )
    (OUT / "cable-check.json").write_text(json.dumps(data, indent=2) + "\n")
    print(
        f"Longest estimated cut {data['minimum_single_blank_length_including_90mm_extras_m']:.3f} m, nominal hot motor drop {data['max_motor_drop_hot_scenario_V']:.3f} V, undeformed jacket overlap {worst:.3f} mm."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    run(parser.parse_args().directory)
