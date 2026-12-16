"""Quasi-static equilibrium of the rotating socket journal in a compliant station guide."""

from dataclasses import dataclass

import numpy as np
from scipy.spatial.transform import Rotation
from scipy.optimize import least_squares

from joint_mount_socket_limits import chain
from load_trial import twist
from pickup_dimensions import HEIGHT, RADIUS
from pickup_guide_geometry import (
    BORE_RADIUS,
    ENTRY,
    ENTRY_RADIUS,
    EXIT,
    JOURNAL_RADIUS,
    CURVATURE,
    THROAT,
)
from stiffness import GEAR_K1_NM_RAD


@dataclass(frozen=True)
class Guide:
    stiffness_n_mm: float = 100
    friction: float = 0.15
    radial_gap_mm: float = BORE_RADIUS - JOURNAL_RADIUS
    center_yz_mm: tuple = (0.0, 0.0)

    # Optional symmetric installed compliance in station tangent/up coordinates.
    compliance_yz_mm_n: tuple[float, float, float] | None = None

    radial_force_ceiling_n: float | None = None

    def compliance_matrix(self):
        if self.compliance_yz_mm_n is None:
            return None
        yy, yz, zz = self.compliance_yz_mm_n
        return np.array([[yy, yz], [yz, zz]], dtype=float)

    def __post_init__(self):
        if self.radial_force_ceiling_n is not None and not (
            np.isfinite(self.radial_force_ceiling_n) and self.radial_force_ceiling_n > 0
        ):
            raise ValueError("guide radial force ceiling must be positive and finite")
        matrix = self.compliance_matrix()
        if matrix is not None and (
            not np.isfinite(matrix).all() or np.linalg.eigvalsh(matrix)[0] <= 0
        ):
            raise ValueError("guide compliance must be finite and positive definite")
        if (
            not np.isfinite(
                [
                    self.stiffness_n_mm,
                    self.friction,
                    self.radial_gap_mm,
                    *self.center_yz_mm,
                ]
            ).all()
            or self.stiffness_n_mm <= 0
            or self.radial_gap_mm < 0
            or not 0 <= self.friction < 1
        ):
            raise ValueError("invalid station guide parameters")


def inlet_samples(free_nose_mm):
    """Include both neighbors of an inlet crossing on a sampled trajectory."""
    near = abs(free_nose_mm - ENTRY) <= 0.30
    crossing = np.flatnonzero(np.diff(free_nose_mm >= ENTRY))
    near[crossing] = near[crossing + 1] = True
    return near


def refine_loaded_pair(seed, evaluate):
    """Resolve an ill-conditioned force split with compressive magnitudes and normals.

    When both sites are loaded, each displaced journal center lies at clearance
    radius along its contact normal. A candidate must still pass the original
    unilateral force residual, including the geometric overlap and friction law.
    """
    pair = seed.reshape(2, 2)
    p0 = np.linalg.norm(pair, axis=1)
    theta0 = np.arctan2(pair[:, 1], pair[:, 0])

    def components(x):
        u = np.column_stack((np.cos(x[2:]), np.sin(x[2:])))
        return (x[:2, None] * u).reshape(4), u

    def gap_error(x):
        force, u = components(x)
        _, detail = evaluate(force)
        radial, gap = detail[4][0], detail[5][0]
        return (radial + gap[:, None] * u).ravel()

    x = least_squares(
        gap_error,
        np.r_[p0, theta0],
        bounds=([0, 0, -np.inf, -np.inf], np.inf),
        jac="3-point",
        x_scale="jac",
        gtol=None,
        ftol=None,
        xtol=1e-12,
        max_nfev=100,
    )
    candidate, _ = components(x.x)
    return (
        candidate
        if np.max(abs(evaluate(candidate)[0])) < np.max(abs(evaluate(seed)[0]))
        else seed
    )


def solve(
    pose,
    C,
    J,
    gravity,
    station,
    local_force_n,
    clutch_nm,
    guide,
    slide=1,
    spin=0,
    *,
    nonlinear_reference_gear=True,
    free_only=False,
    station_origin_mm=None,
):
    """Solve center displacement and radial force together, with sliding friction on the taper or land."""
    n = len(pose)
    tangent = np.cross([0.0, 0.0, 1.0], station)
    up = np.array([0.0, 0.0, 1.0])
    basis = np.vstack([tangent, up])
    azimuth = np.vstack([station, basis])
    origin = (station * RADIUS + HEIGHT * up if station_origin_mm is None
              else np.asarray(station_origin_mm, dtype=float))
    if origin.shape != (3,) or not np.isfinite(origin).all():
        raise ValueError("station origin must contain three finite coordinates in mm")
    socket = pose[:, :3, 3]
    z = pose[:, :3, 2]
    F = np.broadcast_to(np.asarray(local_force_n) @ azimuth, (n, 3))
    process = np.column_stack((F, np.cross(50 * z, F) + 1000 * clutch_nm * z))
    mu = guide.friction
    # Coulomb friction follows a single slip direction in these axial or spinning tests.
    if slide not in (-1, 0, 1) or spin not in (-1, 0, 1) or (spin and slide):
        raise ValueError("choose one sliding mode")

    def deform(w, ix=slice(None)):
        delta = (C[ix] @ w[:, :, None])[:, :, 0]
        if nonlinear_reference_gear:
            added = (J[ix].transpose(0, 2, 1) @ w[:, :, None])[:, :, 0] / 1000
            corr = (
                twist(gravity[ix] + added) - twist(gravity[ix]) - added / GEAR_K1_NM_RAD
            )
            delta += (J[ix] @ corr[:, :, None])[:, :, 0]
        R = Rotation.from_rotvec(delta[:, 3:]).as_matrix() @ pose[ix, :3, :3]
        return socket[ix] + delta[:, :3], R

    support = guide.compliance_matrix()
    k_ref = (
        guide.stiffness_n_mm if support is None else min(10.0, 2 / np.trace(support))
    )

    def contact(x, R, center, *, paired=False):
        axis = R[:, :, 2]
        # The original Ø12 journal occupies tool coordinates 35 through 50.
        # Test the overlap endpoints, land junction and local tangency to the bell.
        x0 = (x - origin) @ station
        direction = axis @ station
        if min(direction) < 0.995:
            raise ValueError("guide requires an aligned station approach")
        nose = x0 + 50 * direction
        tail = x0 + 35 * direction
        near = np.maximum(ENTRY, tail)
        far = np.minimum(EXIT, nose)
        active = far >= near
        slope_yz = (axis @ basis.T) / direction[:, None]
        at_throat = (x - origin) @ basis.T - center + (THROAT - x0)[:, None] * slope_yz
        gradient = np.sum(at_throat * slope_yz, axis=1) / np.maximum(
            1e-12, np.linalg.norm(at_throat, axis=1)
        )
        tangent_plane = np.clip(
            THROAT + gradient / (2 * CURVATURE), near, np.maximum(near, far)
        )
        planes = np.stack(
            (
                near,
                tangent_plane,
                np.clip(THROAT, near, np.maximum(near, far)),
                np.maximum(near, far),
            ),
            axis=1,
        )
        lever = (planes - x0[:, None]) / direction[:, None]
        y = (x - origin) @ basis.T - center
        radial = y[:, None, :] + lever[:, :, None] * (axis @ basis.T)[:, None, :]
        # The oblique cylinder section is elliptic. Its circumscribed radius
        # gives a conservative clearance correction at nonzero inclination.
        gap = (
            guide.radial_gap_mm
            + np.maximum(THROAT - planes, 0) ** 2 * CURVATURE
            - JOURNAL_RADIUS * (1 / direction[:, None] - 1)
        )
        norms = np.linalg.norm(radial, axis=2)
        ii = np.arange(len(x))
        if paired:
            # The bell may touch at its tangent or a clipped endpoint. The
            # cylindrical land can also make a second contact at its far end.
            lead = np.argmax((norms - gap)[:, :3], axis=1)
            idx = np.column_stack((lead, np.full(len(x), 3)))
            sites = planes[ii[:, None], idx]
            enabled = np.column_stack(
                (active, active & (sites[:, 1] > sites[:, 0] + 1e-9))
            )
            return enabled, sites, radial[ii[:, None], idx], gap[ii[:, None], idx], nose
        idx = np.argmax(norms - gap, axis=1)
        return active, planes[ii, idx], radial[ii, idx], gap[ii, idx], nose

    def residual(reaction):
        # The arm/contact wrench uses a frozen local tangent point, updated
        # twice to resolve axial compression and migration along the lead-in.
        x, R = free_x, free_R
        mag = np.linalg.norm(reaction, axis=1)
        u = reaction / np.maximum(mag[:, None], 1e-12)
        center = guide.center_yz_mm
        active, plane, _, _, _ = contact(x, R, center)
        for _ in range(3):
            slope = 2 * CURVATURE * np.maximum(THROAT - plane, 0)
            axial = -(slope + mu * slide) / (1 - slope * mu * slide) * mag
            normal = mag * np.sqrt(1 + slope**2) / (1 - slope * mu * slide)
            rolling = -spin * mu * normal * JOURNAL_RADIUS
            # Radius vector from journal axis to its wall contact opposes reaction.
            arm = (plane - ((socket - origin) @ station))[
                :, None
            ] * station - JOURNAL_RADIUS * (u @ basis)
            rf = reaction @ basis + axial[:, None] * station
            w = process + np.column_stack(
                (rf, np.cross(arm, rf) + rolling[:, None] * station)
            )
            x, R = deform(w)
            active, plane, rad, gap, nose = contact(x, R, center)
        dist = np.linalg.norm(rad, axis=1)
        predicted = (
            -k_ref
            * (np.maximum(0, dist - gap) / np.maximum(dist, 1e-12) * active)[:, None]
            * rad
        )
        return reaction - predicted, (
            x,
            R,
            active,
            plane,
            rad,
            gap,
            nose,
            axial,
            rolling,
            w,
        )

    def paired_residual(flat, ix=slice(None)):
        # Each contact has its own normal and lever. Both move the same liner.
        # A single switched resultant cannot balance moments when both ends touch.
        force = flat.reshape(len(flat), 2, 2)
        total = force.sum(axis=1)
        center = guide.center_yz_mm - total @ support
        mag = np.linalg.norm(force, axis=2)
        u = force / np.maximum(mag[:, :, None], 1e-12)
        active, plane, _, _, _ = contact(free_x[ix], free_R[ix], center, paired=True)
        for _ in range(3):
            slope = 2 * CURVATURE * np.maximum(THROAT - plane, 0)
            axial = -(slope + mu * slide) / (1 - slope * mu * slide) * mag
            normal = mag * np.sqrt(1 + slope**2) / (1 - slope * mu * slide)
            rolling = -spin * mu * normal * JOURNAL_RADIUS
            stem = plane - ((socket[ix] - origin) @ station)[:, None]
            arm = stem[:, :, None] * station - JOURNAL_RADIUS * (u @ basis)
            rf = force @ basis + axial[:, :, None] * station
            moment = np.cross(arm, rf) + rolling[:, :, None] * station
            wrench = process[ix] + np.column_stack((rf.sum(axis=1), moment.sum(axis=1)))
            x, R = deform(wrench, ix)
            active, plane, rad, gap, nose = contact(x, R, center, paired=True)
        # Projection onto the circular clearance. Tangential load vanishes at
        # each contact and each multiplier is compressive or zero.
        test = rad - force / k_ref
        dist = np.linalg.norm(test, axis=2)
        pred = (
            -k_ref
            * (np.maximum(0, dist - gap) / np.maximum(dist, 1e-12) * active)[:, :, None]
            * test
        )
        return (force - pred).reshape(len(flat), 4), (
            x,
            R,
            active.any(axis=1),
            plane,
            rad,
            gap,
            nose,
            axial.sum(axis=1),
            rolling.sum(axis=1),
            wrench,
        )

    free_x, free_R = deform(process)
    # Free axis offset at the inlet is meaningful while approaching. It sets
    # capture capacity before the conical wall can provide restoring force.
    free_dir = free_R[:, :, 2]
    reach = (ENTRY - (free_x - origin) @ station) / (free_dir @ station)
    inlet = (free_x + reach[:, None] * free_dir - origin) @ basis.T - guide.center_yz_mm
    free_entry = np.linalg.norm(inlet, axis=1) + JOURNAL_RADIUS / (free_dir @ station)
    free = dict(
        free_capture_margin_mm=ENTRY_RADIUS - free_entry,
        free_nose_mm=(free_x - origin) @ station + 50 * (free_dir @ station),
    )
    if free_only:
        return free
    dim = 2 if support is None else 4
    evaluate = residual if support is None else paired_residual
    reaction = np.zeros((n, dim))
    if support is not None:
        # Bracket the two-contact force split with the two single-end equilibria.
        # Starting with cancelling signed forces at an open contact makes the
        # sliding friction law nondifferentiable and can stall Newton iteration.
        endpoints, violations = [], []
        for site in range(2):
            indices = slice(2 * site, 2 * site + 2)
            single = np.zeros_like(reaction)
            if site == 1:
                # Axial compression can move the nose onto the land during the
                # loaded solve. The unloaded pose may have only one contact, so
                # seed a needed far-end reaction from the solved near-end load.
                needed = violations[0] > 2e-7
                single[needed, 2:] = endpoints[0][needed, :2]
            for _ in range(16):
                residual_at_site = paired_residual(single)[0][:, indices]
                if np.max(abs(residual_at_site)) < 5e-8:
                    break
                cols = []
                for axis in range(2):
                    probe = single.copy()
                    probe[:, 2 * site + axis] += 0.00002
                    cols.append(
                        (paired_residual(probe)[0][:, indices] - residual_at_site)
                        / 0.00002
                    )
                jac = np.stack(cols, axis=2)
                delta = (
                    np.linalg.pinv(jac, rcond=1e-9) @ residual_at_site[:, :, None]
                )[:, :, 0]
                single[:, indices] -= (
                    delta / np.maximum(1, np.linalg.norm(delta, axis=1) / 20)[:, None]
                )
            endpoints.append(single)
            missed = paired_residual(single)[0].reshape(n, 2, 2)[:, 1 - site, :]
            violations.append(np.linalg.norm(missed, axis=1))
        far_share = violations[0] / np.maximum(violations[0] + violations[1], 1e-14)
        reaction = (
            endpoints[0] * (1 - far_share[:, None]) + endpoints[1] * far_share[:, None]
        )
    for iteration in range(75 if support is not None else 28):
        residual_n, detail = evaluate(reaction)
        if np.max(np.abs(residual_n)) < 2e-7:
            break
        # Refine the numerical derivative near a contact-mode transition.
        increment = 2e-7 if iteration >= 50 else 2e-5
        jac = np.stack(
            [
                (evaluate(reaction + axis * increment)[0] - residual_n) / increment
                for axis in np.eye(dim)
            ],
            axis=2,
        )
        if support is None:
            step = np.linalg.solve(jac, residual_n[:, :, None])[:, :, 0]
        else:
            # Parallel normals on a rotation-locked journal can give an
            # indeterminate force split. The minimum-norm step preserves the
            # observable resultant and avoids singular solves in that limit.
            left, values, right = np.linalg.svd(jac, full_matrices=False)
            projected = (left.transpose(0, 2, 1) @ residual_n[:, :, None])[:, :, 0]
            coefficients = np.divide(
                projected,
                values,
                out=np.zeros_like(projected),
                where=values > values[:, :1] * 1e-8,
            )
            # Limit each Newton mode separately. A nearly indeterminate force
            # split must not suppress the translational correction.
            step = (
                right.transpose(0, 2, 1) @ np.clip(coefficients, -12, 12)[:, :, None]
            )[:, :, 0]
        old = np.linalg.norm(residual_n, axis=1)
        # Backtracking acts independently on each sample near contact onset.
        for _ in range(8):
            next_norm = np.linalg.norm(evaluate(reaction - step)[0], axis=1)
            worse = next_norm > old + 1e-10
            if not worse.any():
                break
            step[worse] *= 0.5
        reaction -= step
    else:
        residual_n, detail = evaluate(reaction)
        if support is not None:
            for i in np.flatnonzero(np.max(abs(residual_n), axis=1) >= 2e-7):
                one = slice(i, i + 1)

                def contact_law(forces):
                    return paired_residual(forces.reshape(1, 4), one)

                reaction[i] = refine_loaded_pair(reaction[i], contact_law)
            residual_n, detail = evaluate(reaction)
        if np.max(abs(residual_n)) >= 2e-7:
            raise ValueError(
                f"guide equilibrium did not converge, residual {np.max(abs(residual_n)):.6g} N"
            )
    x, R, active, plane, rad, gap, nose, axial, rolling, wrench = detail
    contact_forces = None
    if support is not None:
        contact_forces = reaction.reshape(n, 2, 2)
        reaction = contact_forces.sum(axis=1)
    mouth_error = np.maximum.reduce(
        [
            np.linalg.norm(np.cross(origin - s * station - x, R[:, :, 2]), axis=1)
            for s in (0, 18)
        ]
    )
    angle = np.degrees(
        np.arctan2(
            np.linalg.norm(np.cross(R[:, :, 2], station), axis=1), R[:, :, 2] @ station
        )
    )
    return dict(
        x=x,
        R=R,
        radial_n=reaction,
        axial_n=axial,
        flange_wrench_n_nmm=wrench,
        external_joint_nm=(J.transpose(0, 2, 1) @ wrench[:, :, None])[:, :, 0] / 1000,
        drag_nmm=rolling,
        active=active,
        plane=plane,
        nose=nose,
        lateral_mm=mouth_error,
        tilt_deg=angle,
        residual_n=np.max(np.abs(residual_n), axis=1),
        **free,
        **({"contact_radial_n": contact_forces} if support is not None else {}),
        support_displacement_mm=(
            -reaction / k_ref if support is None else -reaction @ support
        ),
    )


def pose_input(layout, parts, q, twin):
    pose, C, J = chain(layout, q, parts)
    angles = np.array([0.0, 45.0])
    coeff = np.linalg.solve(
        np.column_stack([np.cos(np.radians(angles)), np.sin(np.radians(angles))]),
        [-twin.state([0, 0, 0, a]).qfrc_bias[-1] for a in angles],
    )
    gravity = np.zeros_like(q)
    gravity[:, -1] = np.cos(q[:, -1]) * coeff[0] + np.sin(q[:, -1]) * coeff[1]
    return pose, C, J, gravity
