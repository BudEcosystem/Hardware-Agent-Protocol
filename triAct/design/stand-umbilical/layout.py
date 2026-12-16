"""Cable centerline and purchased connector datums in workstation millimetres."""

import math
import numpy as np

CENTER_X, CENTER_Z = 300.0, 123.0
PANEL = 37.5
MALE = 29.9 + 6.1054  # KiCad front copper plane to NorComp's flange face.
SHIM = 2.75
SOCKET = PANEL + SHIM + 0.187 * 25.4  # Measured shim plus female jackpost body.
HOOD = SOCKET - 2.019  # Center the 0.762 mm flange in the 1.2 mm retaining groove.
OD = 0.42 * 25.4
MIN_BEND = 4.25 * 25.4
BOOT_BASE = np.array([111.0, 120.0, 20.0])
azimuth, elevation = np.deg2rad([31.823, 50.031])
BOOT_AXIS = np.array([math.cos(azimuth)*math.cos(elevation), math.sin(azimuth)*math.cos(elevation), math.sin(elevation)])
START = BOOT_BASE + 17.0*BOOT_AXIS
END = np.array([281.0, HOOD+40.15, CENTER_Z])
FINAL_AXIS = np.array([2**-.5, -2**-.5, 0.0])
STROKE = 22.0
# Gauss–Legendre integration of the analytic cubic derivative in millimetres.
nodes, weights = np.polynomial.legendre.leggauss(40)
nodes, weights = (nodes+1)/2, weights/2


def connector_matrix(kind):
    # The 14-contact row is down on both halves. The solder cup axes face the board.
    if kind == 'male':
        return np.array([[-1,0,0,CENTER_X+26.5049], [0,0,1,MALE],
                         [0,1,0,CENTER_Z-6.2992], [0,0,0,1]])
    origin = [CENTER_X-26.5049, SOCKET, CENTER_Z-6.2992] if kind == 'socket' else [CENTER_X, HOOD, CENTER_Z]
    return np.array([[1,0,0,origin[0]], [0,0,-1,origin[1]],
                     [0,1,0,origin[2]], [0,0,0,1]])


def bezier(controls, t):
    a,b,c,d = controls
    t=np.asarray(t)[:,None]
    s=1-t
    p=a*s**3+3*b*s*s*t+3*c*s*t*t+d*t**3
    v=3*((b-a)*s*s+2*(c-b)*s*t+(d-c)*t*t)
    acc=6*((c-2*b+a)*s+(d-2*c+b)*t)
    return p,v,acc


def polygon(pull, first, last):
    end = END + [0,pull,0]
    return np.array([START, START+first*BOOT_AXIS, end-last*FINAL_AXIS, end])


def length(controls):
    return weights @ np.linalg.norm(bezier(controls,nodes)[1],axis=1)


REST = polygon(0,67.817,65.474)
SPAN = length(REST)


def controls(pull):
    """One constant-length shape for an axial plug withdrawal at a fixed hub."""
    if not 0 <= pull <= STROKE:
        raise ValueError("Pull must be between 0 and 22 mm.")
    if pull == 0:
        return REST.copy()
    first = np.interp(pull,[0,11,22],[67.817,81.029,101.281])
    lo,hi = 30.,105.
    assert length(polygon(pull,first,lo)) < SPAN < length(polygon(pull,first,hi))
    for _ in range(28):
        mid = (lo+hi)/2
        if length(polygon(pull,first,mid)) > SPAN:
            hi = mid
        else:
            lo = mid
    return polygon(pull,first,(lo+hi)/2)


def tightest_radius(controls):
    """Find curvature extrema of the cubic, including stationary points and ends."""
    from numpy.polynomial import Polynomial
    a,b,c,d=controls
    v=[Polynomial(q) for q in np.array([3*(b-a),6*(a-2*b+c),3*(-a+3*b-3*c+d)]).T]
    accel=[f.deriv() for f in v]
    cross=[v[i]*accel[j]-v[j]*accel[i] for i,j in ((1,2),(2,0),(0,1))]
    speed2=sum(p*p for p in v)
    normal2=sum(p*p for p in cross)
    roots=(normal2.deriv()*speed2-3*normal2*speed2.deriv()).roots()
    ts=np.array([0.,1.,*(x.real for x in roots if abs(x.imag)<1e-8 and 0 < x.real < 1)])
    return math.sqrt(float(np.min(speed2(ts)**3/normal2(ts))))
