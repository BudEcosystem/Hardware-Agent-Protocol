"""Static elastic and optical sensitivity of the cantilever under specified test loads."""

import itertools, json, math
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "review"
fit = json.loads((OUT / "dock-fit.json").read_text())
E, G, DENS = 69000.0, 26000.0, 2.70e-6  # N/mm², N/mm², kg/mm³
head = np.array(fit["optical"]["head_bounds_mm"])
cam = np.array(fit["optical"]["camera_matrix_world"])
target = np.array(fit["optical"]["label_center_mm"])
stem_start = np.array([-162.0, -142.0, 274.0])
# Axis of positioning stem from the actual camera saddle point. Orientation is
# pinned in the native scene by a transverse 3 mm steel pin.
front = np.array([-112.0, -84.0, 233.0])
away = (front - target) / np.linalg.norm(front - target)
# Blender rotation_difference from local +Z to camera axis (Rodrigues' form).
z = np.array([0.0, 0.0, 1.0])
k = np.cross(z, away)


def skew(v):
    return np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0.0]])


r = np.eye(3) + skew(k) + skew(k) @ skew(k) / (1 + z @ away)
tip = front + 55.5 * away + r @ np.array([0.0, -19.3, 0.0])
nodes = np.array(
    [
        [-170, -73, 57.5],
        [-170, -191, 57.5],
        [-170, -191, 274],
        [-170, -150, 274],
        stem_start,
        tip,
    ]
)


# Root fixed at the dock, Euler-Bernoulli bending plus axial, torsion and
# Timoshenko shear energy. Closed square-tube torsion uses the median-wall
# Bredt relation. The socket is conservatively represented by solid 14 mm
# square stock and the bored 10.4 mm stem by an 8 mm effective round.
def square(b, t):
    d = b - 2 * t
    return (b * b - d * d, (b**4 - d**4) / 12, t * (b - t) ** 3, 0.5)


def circle(d):
    return (math.pi * d * d / 4, math.pi * d**4 / 64, math.pi * d**4 / 32, 0.80)


I = np.eye(3)
tri = []
for i, (a, b) in enumerate(zip(nodes, nodes[1:])):
    v = b - a
    length = np.linalg.norm(v)
    u = v / length
    area, inertia, j, kappa = (
        square(25, 2)
        if i < 3
        else ((196.0, 14**4 / 12, 0.1406 * 14**4, 0.80) if i == 3 else circle(8.0))
    )
    axial = np.outer(u, u)
    cross = I - axial
    stress_comp = axial / (E * area) + cross / (kappa * G * area)
    moment_comp = axial / (G * j) + cross / (E * inertia)
    dD = np.zeros((6, 6))
    dD[:3, :3] = stress_comp
    dD[3:, 3:] = moment_comp
    tri.append((a, b, length, u, area, inertia, j, dD))


# Distinguish the effective stiffness section from the CAD mass. Mesh
# tetrahedral integrals include the hollow tubes, real machining, spindle,
# collar, thumb knob, cross pin, and removable base plate.
segment_for = {
    "lower square tube": 0,
    "vertical square tube": 1,
    "upper square tube": 2,
    "head block and bored socket": 3,
    "captured steel cross pin": 3,
    "camera positioning stem": 4,
    "removable locating plate": -1,
    "captive M5 knob spindle": -1,
    "knurled M5 thumb knob": -1,
}
members = []
for record in fit["carrier_solids"]:
    name = record["name"]
    index = segment_for[name]
    density = (
        7.85e-6
        if name in {"captive M5 knob spindle", "captured steel cross pin"}
        else DENS
    )
    members.append(
        (
            index,
            record["volume_mm3"] * density,
            np.array(record["center_mm"]),
            np.array(record["bounds_mm"]),
            name,
        )
    )
assert {row[-1] for row in members} == set(segment_for)
carrier_mass = sum(row[1] for row in members)


def at_point(fpoint, pos):
    t = np.eye(6)
    t[3:, :3] = skew(fpoint - pos)
    return t


quad = np.polynomial.legendre.leggauss(4)


def displacement(loads):
    # Unit-load / virtual-work integration of the complete serial frame.
    d = np.zeros(6)
    for idx, (a, b, length, u, area, inertia, j, compliance) in enumerate(tri):
        for xi, w in zip(*quad):
            l = (xi + 1) * length / 2
            pos = a + u * l
            resultant = np.zeros(6)
            for point, force in loads:
                resultant += at_point(point, pos) @ np.r_[force, [0, 0, 0]]
            # Integrate the native straight stock downstream of this cut.
            # The socket and its cross pin are discrete peripheral masses.
            for segment, member_mass, center, bounds, name in members:
                if segment < idx:
                    continue
                portion = member_mass
                cg = center
                if segment == idx and name in {
                    "lower square tube",
                    "vertical square tube",
                    "upper square tube",
                }:
                    span = float((bounds[1] - bounds[0]) @ abs(u))
                    offset = float((pos - center) @ u)
                    remaining = np.clip(span / 2 - offset, 0, span)
                    cg = center + u * (span / 2 - remaining / 2)
                    portion *= remaining / span
                elif segment == idx and (center - pos) @ u < 0:
                    continue
                resultant += at_point(cg, pos) @ np.array(
                    [0, 0, -portion * 9.81, 0, 0, 0]
                )
            d += w * length / 2 * (at_point(tip, pos).T @ compliance @ resultant)
    return d


gran = 10.5 * 25.4 / 600 * 10
corners = target + np.array(
    [[x * gran, y * gran, 0] for x, y in ((-1, 1), (1, 1), (1, -1), (-1, -1))]
)


def pixels(d, pivot=tip):
    # Linearized seat motion; small-angle effects on BOTH pupil location and
    # orientation enter object coordinates through the pose of the whole head.
    t = d[:3]
    omega = d[3:]
    v = corners - cam[:3, 3] - t - np.cross(omega, corners - pivot)
    cv = v @ cam[:3, :3]
    return np.column_stack(
        [
            1344 + cv[:, 0] / (-cv[:, 2]) * 2688 * 16 / 7.795,
            768 - cv[:, 1] / (-cv[:, 2]) * 2688 * 16 / 7.795,
        ]
    )


zero = np.zeros(6)
basepx = pixels(zero)


def error(d, pivot=tip):
    return float(np.linalg.norm(pixels(d, pivot) - basepx, axis=1).max())


mass = 1.25
cases = [np.array([x, y, z]) for x, y, z in itertools.product(*zip(head[0], head[1]))]
gravity = [
    displacement([(point, np.array([0.0, 0.0, -mass * 9.81]))]) for point in cases
]
selfweight = displacement([])
cable_point = front + 81 * away
unit = np.column_stack(
    [displacement([(cable_point, force)]) - selfweight for force in np.eye(3)]
)
# Operator can strain-relieve the lead to the tube; the permitted residual force
# is a bench acceptance value. Bound any orientation by the largest singular value.
pxunit = np.array(
    [(pixels(unit[:, i] * 0.01) - basepx) / 0.01 for i in range(3)]
).transpose(1, 2, 0)
force_px = max(np.linalg.svd(j, compute_uv=False)[0] for j in pxunit)
# Between any two seatings a pin may go from one side to the other. Maximum
# whole diametral clearance (4.008 - 3.998) per pin, oppositely at each end.
pin = np.array([-189.0, -99.0, 36.0])
sep = 51
pads = np.array([[-207, -100], [-160, -94], [-197, -47]], float)
sensitivity = []
for ex, ey, yaw, z0, z1, z2 in itertools.product((-1, 1), repeat=6):
    dz, rx, ry = np.linalg.solve(
        np.c_[np.ones(3), pads[:, 1] - pin[1], -(pads[:, 0] - pin[0])],
        np.array([z0, z1, z2]) * 0.0025,
    )
    q = np.array([ex * 0.010, ey * 0.010, dz, rx, ry, yaw * 0.020 / sep])
    sensitivity.append(error(q, pin))
# Maximum root bending force couple, including member self-weight, 3g inertial
# challenge and a 5N cable tug in the most adverse axis. Used as a fixture proof load.
root = nodes[0]


def interface_moment(datum):
    moment = sum(
        (np.cross(center - datum, [0, 0, -m * 9.81]) for _, m, center, _, _ in members),
        np.zeros(3),
    )
    return max(
        np.linalg.norm(3 * (moment + np.cross(c - datum, [0, 0, -mass * 9.81])))
        for c in cases
    ) + 5 * np.linalg.norm(cable_point - datum)


locations = {
    "beam_root": root,
    "post_center": np.array([-140.0, -73.0, 36.0]),
    "captive_screw": np.array([-200.0, -73.0, 36.0]),
}
moments = {n: float(interface_moment(c) / 1000) for n, c in locations.items()}
max_root = max(moments.values()) * 1000
# Three-point support can resist overturning only while all three pads stay
# seated. Use each real pad-pair as a hinge; account for favourable gravity as
# well as the most adverse cable-pull direction. Reserve 1.5x this demand.
clamp = np.array([-200.0, -73.0, 36.0])
pad3 = np.c_[pads, np.full(3, 36.0)]
preload = []
for p, q in zip(pad3, np.roll(pad3, -1, axis=0)):
    u = (q - p) / np.linalg.norm(q - p)
    arm = np.cross(u, clamp - p)[2]
    assert arm > 0
    tube_m = sum(
        np.cross(center - p, [0, 0, -3 * 9.81 * m]) @ u
        for _, m, center, _, _ in members
    )
    head_m = max(np.cross(c - p, [0, 0, -3 * 9.81 * mass]) @ u for c in cases)
    worst_tug = 5 * np.linalg.norm(np.cross(u, cable_point - p))
    preload.append(
        dict(
            edge=[p.tolist(), q.tolist()],
            retainer_arm_mm=float(arm),
            minimum_preload_N=max(0.0, (head_m + tube_m + worst_tug) / arm),
        )
    )
# Floor stability uses actual levelling-foot centres. A measured test must
# prove the complete loader supports the least-favourable edge on its own.
feet = np.array([[-312, -58], [-310, -88], [-56, -167], [-137, -56]], float)
# Clockwise / counterclockwise invariant normals towards interior.
cg = feet.mean(axis=0)
edge_demands = []
for a, b in zip(feet, np.roll(feet, -1, axis=0)):
    n = np.array([-(b - a)[1], (b - a)[0]])
    n /= np.linalg.norm(n)
    n *= np.sign(n @ (cg - a))
    selfmoment = sum(
        9.81 * m * (n @ (center[:2] - a)) for _, m, center, _, _ in members
    )
    headmoment = min(9.81 * mass * (n @ (c[:2] - a)) for c in cases)
    edge_demands.append(
        dict(
            edge=[a.tolist(), b.tolist()],
            additional_host_restoring_Nm=max(
                0.0, (2 * 5 * head[1, 2] - selfmoment - headmoment) / 1000
            ),
        )
    )
thermal = error(np.r_[(tip - root) * 23.4e-6, [0, 0, 0]])
force_limit = 0.5
# Upper bounds over every beam section, using the largest downstream mass
# lever arm to either end, the worst head centre and an arbitrary 5 N lead tug.
# Bending, torsion and shear are independently maximized (conservative).
sections = []
for i, (a, b, L, u, A, inertia, j, compliance) in enumerate(tri):
    downstream = [row for row in members if row[0] >= i]
    mass_d = sum(row[1] for row in downstream)
    transverse = 3 * 9.81 * (mass_d + mass) + 5
    moment_i = max(
        3
        * 9.81
        * (
            mass * max(np.linalg.norm(c - p) for c in cases)
            + sum(
                m
                * max(
                    np.linalg.norm(c - p)
                    for c in itertools.product(*zip(bounds[0], bounds[1]))
                )
                for _, m, _, bounds, _ in downstream
            )
        )
        + 5 * np.linalg.norm(cable_point - p)
        for p in (a, b)
    )
    if i < 3:
        c = 25 / np.sqrt(2)
        torsional_modulus = 2 * 23**2 * 2
    elif i == 3:
        c = 14 / np.sqrt(2)
        torsional_modulus = 0.208 * 14**3
    else:
        c = 4
        torsional_modulus = j / c
    sig = transverse / A + moment_i * c / inertia
    tau = 2 * transverse / A + moment_i / torsional_modulus
    sections.append(
        dict(
            segment=i + 1,
            force_upper_N=transverse,
            moment_upper_Nmm=moment_i,
            elastic_section_von_mises_upper_MPa=float(np.hypot(sig, np.sqrt(3) * tau)),
        )
    )
out = dict(
    schema="triact.reader-dock-elastic/1",
    model_sha256=fit["model_sha256"],
    beam_nodes_mm=nodes.tolist(),
    material=dict(
        name="EN AW-6060 T6 extruded stock",
        elastic_modulus_GPa=69,
        shear_modulus_GPa=26,
        density_kg_m3=2700,
    ),
    section_elastic_upper_bounds=sections,
    accept_head_mass_kg=mass,
    head_bbox_mm=head.tolist(),
    carrier_solid_mass_kg=carrier_mass,
    carrier_member_masses_kg={name: m for _, m, _, _, name in members},
    static_survey_sag_max_mm=max(np.linalg.norm(d[:3]) for d in gravity),
    static_angular_deflection_max_mrad=1000
    * max(np.linalg.norm(d[3:]) for d in gravity),
    static_optical_displacement_max_px=max(map(error, gravity)),
    variable_cable_sensitivity_px_per_N=float(force_px),
    residual_variable_cable_force_max_N=force_limit,
    maximum_diametral_pin_clearance_mm=0.010,
    maximum_pad_height_change_between_visits_mm=0.0025,
    pin_and_pad_registration_bound_px=max(sensitivity),
    tube_thermal_translation_px_per_K=thermal,
    example_delta_temperature_K=2,
    repeat_change_first_order_budget_px=max(sensitivity)
    + 2 * thermal
    + force_limit * force_px,
    qualified_profile_example_px=5,
    interface_test_moments_Nm=moments,
    maximum_interface_test_moment_Nm=max_root / 1000,
    at_3g_and_5N_shear_N=3 * 9.81 * (mass + carrier_mass) + 5,
    pad_edges=preload,
    required_captive_preload_N=1.5 * max(item["minimum_preload_N"] for item in preload),
    equivalent_pull_test_N_at_40mm_lever=2 * max_root / 40,
    required_stability_factor_on_5N_tug=2,
    post_and_fastener_qualification="Moment/retention requirements for bench proof. No tested torque-to-clamp-force or joint stiffness is assumed.",
    gravity_and_5N_tipping_edge_requirement=edge_demands,
    maximum_extra_required_edge_restoring_Nm=max(
        x["additional_host_restoring_Nm"] for x in edge_demands
    ),
)
(OUT / "mechanics.json").write_text(json.dumps(out, indent=2) + "\n")
for k, v in out.items():
    if isinstance(v, (float, int)):
        print(k, round(v, 5))
