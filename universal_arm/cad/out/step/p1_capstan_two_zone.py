from build123d import *

# Support-free TendoBrick v1.3.1 Two-Zone Capstan Drum (45-deg self-supporting underside transition)
with BuildPart() as bp:
    # Zone B: Reinforced Ø32mm x 10mm cheek flange (z = 0..10 mm)
    Cylinder(radius=16.0, height=10.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    # Zone A: Winding drum Ø16mm x 11mm (z = 10..21 mm)
    with Locations((0, 0, 10.0)):
        Cylinder(radius=8.0, height=11.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    # 45-deg support-free conical transition from Ø16mm to Ø24mm (z = 21..25 mm)
    with Locations((0, 0, 21.0)):
        Cone(bottom_radius=8.0, top_radius=12.0, height=4.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    # Top retaining cheek Ø24mm x 2.0mm (z = 25..27 mm)
    with Locations((0, 0, 25.0)):
        Cylinder(radius=12.0, height=2.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    # Hex socket for 12mm AF (R_circum = 6.9282 mm) brass hex hub in Zone B (z = 0..10 mm)
    with BuildSketch(Plane.XY) as sk_hex:
        RegularPolygon(radius=6.9282, side_count=6)
    extrude(sk_hex.sketch, amount=10.0, mode=Mode.SUBTRACT)
    # Central Ø6.2mm shaft bore through Zone A + top cheek
    with Locations((0, 0, 10.0)):
        Cylinder(radius=3.1, height=17.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

part = bp.part
