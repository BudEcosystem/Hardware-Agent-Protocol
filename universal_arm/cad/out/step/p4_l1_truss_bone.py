from build123d import *

# TendoBrick v1.3.1 L1 P4_LINK_BONE (205mm span, 47mm wide x 24mm deep twin-CFRP frame)
with BuildPart() as bp:
    Box(205.0, 47.0, 24.0, align=(Align.MIN, Align.CENTER, Align.CENTER))
    # Internal hollow tendon corridor (33mm wide x 18mm tall, clearing ±15.25mm tendons)
    with Locations((12.0, 0.0, 0.0)):
        Box(181.0, 33.0, 18.0, align=(Align.MIN, Align.CENTER, Align.CENTER), mode=Mode.SUBTRACT)
    # 5 weight-reduction truss pockets through top/bottom walls
    for x in (32.0, 66.0, 100.0, 134.0, 168.0):
        with Locations((x, 0.0, 0.0)):
            Box(22.0, 26.0, 26.0, align=(Align.CENTER, Align.CENTER, Align.CENTER), mode=Mode.SUBTRACT)
    # Twin Ø4.1mm CFRP rod channels at y = ±20.0 mm
    for y in (-20.0, 20.0):
        with Locations((0.0, y, 0.0)):
            Cylinder(radius=2.05, height=205.0, rotation=(0, 90, 0), align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

part = bp.part
