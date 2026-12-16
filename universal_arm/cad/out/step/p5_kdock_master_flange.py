import math
from build123d import *

# TendoBrick v1.3.1 P5_KDOCK_COUPLER Ø74mm x 14mm Master Flange (PETG-HS)
with BuildPart() as bp:
    Cylinder(radius=37.0, height=14.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    # Central Ø15mm hollow Al barrel socket (z = 0..10mm) and Ø8mm TSA rod bore through
    Cylinder(radius=7.5, height=10.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
    Cylinder(radius=4.0, height=14.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
    # 3x Ø20.2mm x 7.2mm N52 steel-cup pot magnet pockets at 120 deg (r = 22mm, angles 60, 180, 300)
    for deg in (60.0, 180.0, 300.0):
        rad = math.radians(deg)
        with Locations((22.0 * math.cos(rad), 22.0 * math.sin(rad), 6.8)):
            Cylinder(radius=10.1, height=7.2, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
    # 3x radial V-groove dowel pin relief pockets at 0, 120, 240 deg (r = 28mm)
    for deg in (0.0, 120.0, 240.0):
        rad = math.radians(deg)
        with Locations(Location((28.0 * math.cos(rad), 28.0 * math.sin(rad), 10.0), (0, 0, deg))):
            Box(11.0, 8.5, 4.0, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

part = bp.part
