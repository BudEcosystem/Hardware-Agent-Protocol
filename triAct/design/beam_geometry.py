"""Gemko CAD trial profile. Right-hand input angles are about pod +Z / stand +Y."""
from math import sin,cos,radians,hypot,isfinite
MIN_ANGLE_DEG=-18.0
MAX_ANGLE_DEG=18.0
CRANK_RADIUS_MM=11.4
CRANK_INDEX_DEG=38.0
# Exact tangent of the registered first Bowden span, defined by delta Y=-7 and Z=-18.
LOWER_Y=7/hypot(7,18)
LOWER_Z=18/hypot(7,18)
def limit(value,low,high):
    if not isfinite(value) or not low<=value<=high:raise ValueError(f'{value!r} outside [{low}, {high}]')
    return value
def input_angle_deg(q):
    return 18.0*limit(q,-1.,1.)
def eye_xz(angle_deg):
    a=radians(CRANK_INDEX_DEG+limit(angle_deg,MIN_ANGLE_DEG,MAX_ANGLE_DEG))
    return (53+CRANK_RADIUS_MM*cos(a),224-CRANK_RADIUS_MM*sin(a))
def lower_free_mm(angle_deg):
    return (eye_xz(angle_deg)[1]-197.)/LOWER_Z
def selector_travel_mm(angle_deg):
    """Outward selector/grip travel in +X from the fully pushed CAD endpoint."""
    return lower_free_mm(MIN_ANGLE_DEG)-lower_free_mm(angle_deg)
def selector_fraction(angle_deg):
    return selector_travel_mm(angle_deg)/selector_travel_mm(MAX_ANGLE_DEG)
