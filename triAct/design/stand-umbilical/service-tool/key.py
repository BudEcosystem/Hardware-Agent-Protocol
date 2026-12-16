"""Single ground-tip offset steel key. Coordinates in millimetres: radial, axial, tangential."""
from math import atan2, cos, pi, sin
import numpy as np

RADIUS = 1.5
BEND = 3.0
WIDTH = 2.8
THICKNESS = 0.64
DEPTH = 0.80
LEVER = 21.0
GRIP_AT = 16.0
GRIP_R = 5.0
HALF_SWEEP = 92.0
BACKOUT = 3.40
WITHDRAW = 4.0
LIFT = 68.0


def line(member, parameter):
    """Parametrization by centerline arc length (mm), giving radius from axis, depth, tangent angle."""
    if member == 'stem':
        return 0.0, parameter, 0.0
    if member == 'elbow':
        a = parameter / BEND
        return BEND*(1-cos(a)), 6+BEND*sin(a), a
    if member == 'grip':
        return GRIP_AT, 9.0, pi/2
    return parameter, 9.0, pi/2


MEMBERS = {'stem': (-DEPTH, 6.), 'elbow': (0., BEND*pi/2), 'bar': (BEND, LEVER),
           'grip': (0., 0.)}


def solid():
    """Native fabrication surface. Planar parallel faces over the entire working tip."""
    corner = atan2(THICKNESS, WIDTH)
    phis = sorted(set(np.linspace(0, 2*pi, 64, endpoint=False).tolist()
                      + [corner, pi-corner, pi+corner, 2*pi-corner]))
    rings = [(0., s, 0.) for s in [-DEPTH, .4, 3.3, 6.]]
    rings.extend(line('elbow', a) for a in np.linspace(0, BEND*pi/2, 33)[1:])
    rings.append(line('bar', LEVER))
    vertices, faces = [], []
    for i, (r, s, a) in enumerate(rings):
        blend = np.clip((s-.4)/(3.3-.4), 0, 1) if i <= 2 else 1
        for phi in phis:
            tip_radius = min(RADIUS, WIDTH/2/max(abs(cos(phi)), 1e-12),
                             THICKNESS/2/max(abs(sin(phi)), 1e-12))
            radius = tip_radius + blend*(RADIUS-tip_radius)
            vertices.append((r+radius*cos(phi)*cos(a), s-radius*cos(phi)*sin(a), radius*sin(phi)))
    n = len(phis)
    nose=len(vertices)
    vertices.append((0., -DEPTH, 0.))
    faces.extend((nose,k,(k+1)%n) for k in range(n))
    for i in range(len(rings)-1):
        for k in range(n):
            a = i*n+k
            b = i*n+(k+1)%n
            faces.extend(((a, a+n, b), (b, a+n, b+n)))
    off = (len(rings)-1)*n
    end=len(vertices)
    vertices.append((LEVER,9.,0.))
    faces.extend((end,off+(k+1)%n,off+k) for k in range(n))
    return np.asarray(vertices), np.asarray(faces)
