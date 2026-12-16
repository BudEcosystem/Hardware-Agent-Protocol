from build123d import *

# REMEDIATED TendoBrick P1 Motor Pod: Open-Top Front-Faceplate Mount (zero PETG wrap around hot DC motor can!)
# Clamps ONLY the front gearbox faceplate (32x32mm) with a 1.5mm air gap + open top over the motor barrel.
with BuildPart() as bp:
    # Base mounting rail (56 x 40 x 6 mm)
    Box(56.0, 40.0, 6.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    # Front gearbox bulkhead flange (10 mm thick at x = +18..+28 mm)
    with Locations((23.0, 0, 6.0)):
        Box(10.0, 40.0, 28.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    # Gearbox output clearance bore (Ø18mm)
    with Locations((23.0, 0, 20.0)):
        Cylinder(radius=9.0, height=12.0, rotation=(0, 90, 0), align=(Align.CENTER, Align.CENTER, Align.CENTER), mode=Mode.SUBTRACT)
    # Rear open-top U-cradle support saddle (only 8 mm wide at x = -28..-20 mm, 1.5mm air gap to Ø24.4mm motor -> Ø27.4mm saddle)
    with Locations((-24.0, 0, 6.0)):
        Box(8.0, 40.0, 16.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    with Locations((-24.0, 0, 20.0)):
        Cylinder(radius=13.7, height=10.0, rotation=(0, 90, 0), align=(Align.CENTER, Align.CENTER, Align.CENTER), mode=Mode.SUBTRACT)
    # Side cooling stiffening ribs (x = -20..+18 mm, y = ±17.5 mm, z = 6..14 mm — fully open top & sides!)
    for y in (-17.5, 17.5):
        with Locations((-1.0, y, 6.0)):
            Box(38.0, 5.0, 8.0, align=(Align.CENTER, Align.CENTER, Align.MIN))

part = bp.part
