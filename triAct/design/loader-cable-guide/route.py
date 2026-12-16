"""Millimetre cable and open guide datums. Hub to loader in the installed frame."""
import math
import numpy as np

OD = 7.3
TARGET = 1459.25983
HUB = (358., 112.5, 123.)
TRAY = (-443.7, 32., 16.)
R_HUB = 129.
R_LOADER = 119.
R_BOW = 127.
REAR = 280.
LEFT = -580.
CENTRE = -30.
LOW_Z = 3.85
GUIDE_LIFT = 1.60
HALF_GUIDE_DEG = 13.


def length(points):
    return np.linalg.norm(np.diff(points, axis=0), axis=1).sum()


def smooth(t):
    t = np.clip(t, 0, 1)
    return t*t*t*(10+t*(-15+6*t))


def path(theta, h=0., t=0., step=.65, stations=False):
    # Left hairpin may translate freely. Two straight limbs gain the sum of both
    # withdrawals. All radii and the entire rear guide remain fixed in space.
    left = LEFT - (h+t)/2
    c = np.array([HUB[0], HUB[1]+h])
    heading = math.pi/2
    points = []; distances = []; curvatures = []; s = 0.

    def append(n, xy, seglen, k=0.):
        nonlocal s, c
        curvatures.extend([k]*n); points.append(xy[:-1]); distances.append(s+np.linspace(0,seglen,n+1)[:-1]); s += seglen; c = xy[-1]

    def line(d):
        assert d > -.00001, d
        if d<1e-7: return
        n=max(1,math.ceil(d/step))
        append(n, c + np.linspace(0,d,n+1)[:,None]*np.array([math.cos(heading),math.sin(heading)]), d)

    def arc(radius, turn):
        nonlocal heading
        n=math.ceil(abs(radius*turn)/step)
        signed=math.copysign(radius,turn); angle=heading+np.linspace(0,turn,n+1)
        xy=c+signed*np.stack((np.sin(angle)-math.sin(heading),math.cos(heading)-np.cos(angle)),axis=1)
        append(n, xy, abs(radius*turn), 1/radius); heading+=turn

    line(REAR-R_HUB-c[1]); hub_arc = s
    arc(R_HUB, math.pi/2)
    line(c[0] - (CENTRE+2*R_BOW*math.sin(theta)))
    arc(R_BOW,theta); arc(R_BOW,-theta); bottom=s
    arc(R_BOW,-theta); arc(R_BOW,theta)
    line(c[0] - (left+R_LOADER))
    arc(R_LOADER,math.pi/2); line(c[1] - (TRAY[1]+R_LOADER)); arc(R_LOADER,math.pi/2)
    tray_arc = s; line(TRAY[0]-t-c[0]);
    xy=np.vstack([*points,c]); ss=np.concatenate([*distances,[s]])
    z=LOW_Z+(HUB[2]-LOW_Z)*(1-smooth((ss-hub_arc)/485.))+(TRAY[2]-LOW_Z)*(1-smooth((tray_arc-ss)/220.))
    # The shallow ramp at the shoe raises this brief reach off the desk.
    z += GUIDE_LIFT*(1-smooth((abs(ss-bottom)-38.)/135.))
    xyz = np.column_stack((xy,z))
    if stations: return xyz,ss,np.array(curvatures),hub_arc,bottom,tray_arc
    return xyz


def angle():
    lo,hi=.25,1.37
    for _ in range(42):
        m=(lo+hi)/2
        if length(path(m,step=.25)) < TARGET: lo=m
        else: hi=m
    assert abs(length(path(m,step=.25))-TARGET)<.001
    return m


def bottom_y(theta):
    return REAR-2*R_BOW*(1-math.cos(theta))
