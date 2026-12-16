"""TA90-A mating faces and parametric straight link; dimensions in mm."""

import math
import cadquery as cq
from kit import BOLT_R, FACE_R, FACE_T, KEY_R, LINK_MM, PILOT_R, PILOT_H, THROAT_R


def disc(r, z, height, center=(0.0, 0.0)):
    return cq.Solid.makeCylinder(r, height, cq.Vector(*center, z))


def ring(ro, ri, z, h):
    return disc(ro, z, h).cut(disc(ri, z - 1, h + 2))


def bolt_circle(part, z, h, pitch_radius, hole_radius, count, phase):
    for i in range(count):
        angle = math.radians(phase + 360 * i / count)
        xy = pitch_radius * math.cos(angle), pitch_radius * math.sin(angle)
        part = part.cut(disc(hole_radius, z, h, xy))
    return part


def input_face(radius=FACE_R):
    plate = ring(radius, THROAT_R, 0, FACE_T).cut(
        disc(PILOT_R + 0.04, -1, PILOT_H + 1.25)
    )
    plate = bolt_circle(plate, -1, 5.5, KEY_R, 2.01, 4, 0)
    return bolt_circle(plate, -1, FACE_T + 2, BOLT_R, 3.3, 4, 45)


def output_face(z):
    plate = ring(FACE_R, THROAT_R, z - FACE_T, FACE_T)
    plate = plate.fuse(ring(PILOT_R, THROAT_R, z, PILOT_H))
    plate = plate.cut(disc(2, z - 7, 8, (KEY_R, 0)))
    return bolt_circle(plate, z - FACE_T - 1, FACE_T + 2, BOLT_R, 2.5, 4, 45)


def link(length=LINK_MM):
    if (
        isinstance(length, bool)
        or not isinstance(length, (int, float))
        or not math.isfinite(length)
        or length <= 2 * FACE_T
    ):
        raise ValueError(
            "Link length must leave a positive tube length between the two flange plates"
        )
    return (
        input_face()
        .fuse(ring(22, 16, FACE_T, length - 2 * FACE_T), output_face(length))
        .clean()
    )
