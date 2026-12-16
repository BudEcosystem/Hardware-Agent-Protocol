"""Check the clamp's added material against every immediate TA90 receiver and its seam."""

import json
from pathlib import Path

import cadquery as cq
import numpy as np
from cad import clock_pin, elbow, link, location
from check_fit import overlap
from joint_mount import produced_parts
from joint_mount_retention_coupon import clamp, clock
from kit import EXITS, Layout, ROOT
from seam_service_cad import bbox, nearby, seated

B = ROOT / "generated/post-mount"
C = B / "dynamic-loads/power/brake-faults/coupon"


def radial_bound(shape):
    # Enclose the entire original solid, through every possible axial rotation.
    lo, hi = bbox(shape)
    rmin = np.linalg.norm(np.maximum(0, np.maximum(lo[:2], -hi[:2])))
    rmax = np.linalg.norm(np.maximum(abs(lo[:2]), abs(hi[:2])))
    pad = 0.0001
    h = hi[2] - lo[2] + 2 * pad
    z = lo[2] - pad
    outer = cq.Solid.makeCylinder(rmax + pad, h, cq.Vector(0, 0, z))
    if rmin > pad:
        outer = outer.cut(
            cq.Solid.makeCylinder(rmin - pad, h + 0.002, cq.Vector(0, 0, z - 0.001))
        )
    return outer


def check():
    stock = produced_parts()
    rotor = cq.importers.importStep(str(C / "rotor.step")).val()
    # Use the exact added disc. Its radial bounds come from the dimensioned
    # annulus, avoiding the central void lost by an axis-aligned box.
    changes = {
        "rotor-extension": rotor.cut(stock["output-adapter"][0]).clean(),
        **clamp(),
    }
    envelopes = {
        k: (s if k == "rotor-extension" else radial_bound(s))
        for k, s in changes.items()
    }
    hardware = dict(
        zip(
            ("seam/screw", "seam/washer"),
            sorted(seated().Solids(), key=lambda s: -s.Volume()),
            strict=True,
        )
    )
    seam = {
        n: hardware[k].moved(location(np.asarray(T)))
        for n, k, T in json.loads((B / "placement.json").read_text())
        if n.startswith("seam-1-")
    }
    arm = Layout.read(B / "layout.json")
    summary = {}
    for receiver, parts in [
        ("joint", {k: s[0] for k, s in stock.items()}),
        ("link", {"link": link()}),
        ("elbow", {"elbow": elbow()}),
        (
            "microscope spindle tool",
            {
                "spindle tool": cq.importers.importStep(
                    str(ROOT / "generated/microscope-cup-tool.step")
                ).val()
            },
        ),
    ]:
        bodies = {k: s.moved(location(EXITS["joint"])) for k, s in parts.items()}
        bodies.update(seam)
        possible = []
        for name, env in envelopes.items():
            for other, body in bodies.items():
                if nearby(bbox(env), bbox(body), 0.001) and overlap(env, body) > 1e-5:
                    possible.append((name, other))
        hits = []
        # A single verified intersection rejects a mate. Report exact quarter-
        # turn home positions as convenient first-article reproduction poses.
        for angle in (0, 90, 180, 270):
            for a, b in possible:
                body = clock(bodies[b], angle)
                for bank in (15, 195):
                    part = clock(changes[a], bank)
                    if nearby(bbox(part), bbox(body), 0.001):
                        v = overlap(part, body)
                        if v > 1e-4:
                            hits.append(
                                dict(
                                    clamp_part=a,
                                    bank_deg=bank,
                                    receiver_part=b,
                                    clock_deg=angle,
                                    overlap_mm3=v,
                                )
                            )
        summary[receiver] = dict(
            all_angle_envelope_candidates=possible,
            exact_intersections=hits,
            classification=(
                "interference"
                if hits
                else (
                    "all-angle added-material clearance"
                    if not possible
                    else "requires additional angular screening"
                )
            ),
        )
    out = C / "receiver-clearance.json"
    out.write_text(
        json.dumps(
            dict(
                commissioned_successors=[
                    arm.modules[i + 1][0]
                    for i, (kind, _) in enumerate(arm.modules[:-1])
                    if kind == "joint"
                ],
                receivers=summary,
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    check()
