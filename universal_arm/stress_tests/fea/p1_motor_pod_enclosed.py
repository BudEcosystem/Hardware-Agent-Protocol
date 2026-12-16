from build123d import *

# TendoBrick v1.3.1 P1 Motor Pod PETG Cradle (baseline enclosed collar around JGY-370 Ø24.4mm motor barrel)
with BuildPart() as bp:
    # Base mounting saddle (56 x 40 x 32 mm)
    Box(56.0, 40.0, 32.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    # Motor barrel bore (Ø24.8mm horizontal along X, centered at z = 18mm)
    with Locations((0, 0, 18.0)):
        Cylinder(radius=12.4, height=56.0, rotation=(0, 90, 0), align=(Align.CENTER, Align.CENTER, Align.CENTER), mode=Mode.SUBTRACT)
    # Gearbox face pocket on +X end (32 x 32 x 10 mm)
    with Locations((23.0, 0, 18.0)):
        Box(10.0, 32.0, 26.0, align=(Align.CENTER, Align.CENTER, Align.CENTER), mode=Mode.SUBTRACT)

part = bp.part
