"""Export the exact KiCad copper and component locations the cartridge study imports."""

from pathlib import Path
import json
import pcbnew as K

P = Path(__file__).resolve().parent
r = P / "review"
r.mkdir(exist_ok=True)


def XY(pos):
    return [pos.x / 1e6, pos.y / 1e6]


def pads(board, refs, world):
    rows = []
    for ref in refs:
        f = board.FindFootprintByReference(ref)
        for p in sorted(f.Pads(), key=lambda x: x.GetNumber()):
            x, y = XY(p.GetPosition())
            bbox = p.GetBoundingBox()
            rows.append(
                dict(
                    ref=ref,
                    pin=p.GetNumber(),
                    net=p.GetNetname().lstrip("/"),
                    layer="B.Cu" if p.IsOnLayer(K.B_Cu) else "F.Cu",
                    board_xy_mm=[x, y],
                    world_center_mm=world(x, y, p.IsOnLayer(K.B_Cu)),
                    board_xy_size_mm=[bbox.GetWidth() / 1e6, bbox.GetHeight() / 1e6],
                    shape="round" if p.GetShape() == K.PAD_SHAPE_CIRCLE else "rect",
                )
            )
    return rows


main = K.LoadBoard(str((P / "main/pod-clutch.kicad_pcb").resolve()))
head = K.LoadBoard(str((P / "head/clutch-head.kicad_pcb").resolve()))
wm = lambda x, y, back: [x - 100, 80 - y, 39.84 if back else 40.64]
wh = lambda x, y, back: [13.20 if back else 14.0, x - 100 + 1.90, 36.70 - y + 100.0]
newpads = pads(main, ["J5", "R28", "R29", "R30", "R31"], wm)
bodies = []
for ref in ["R28", "R29", "R30", "R31"]:
    f = main.FindFootprintByReference(ref)
    x, y = XY(f.GetPosition())
    p1, p2 = [p["world_center_mm"] for p in newpads if p["ref"] == ref]
    bodies.append(
        dict(
            ref=ref,
            world_center_mm=[x - 100, 80 - y, 39.84 - 0.275],
            nominal_xyz_mm=[0.8, 1.6, 0.55] if abs(p1[0] - p2[0]) < 0.01 else [1.6, 0.8, 0.55],
            clearance_reserve_height_mm=0.75,
        )
    )
sen = []
for sensor_ref in ["U1", "U2"]:
    f = head.FindFootprintByReference(sensor_ref)
    x, y = XY(f.GetPosition())
    o = wh(x, y, False)
    sen.append(
        dict(
            ref=sensor_ref,
            role="engaged" if sensor_ref == "U1" else "released",
            base_center_mm=o,
            optic_mm=[o[0] + 1.24, o[1], o[2]],
            nominal_body_xyz_mm=[1.60, 2.26, 1.4],
            beam_direction="+Y",
            detector_side="-Y",
            slot_nominal_mm=1.20,
            slot_min_mm=1.10,
            aperture_z_mm=0.12,
        )
    )
out = dict(
    unit="millimetre, cartridge local",
    main=dict(j5_and_passive_pads=newpads, added_bodies=bodies),
    head=dict(
        substrate_min_mm=[13.20, 1.9, 27.7],
        substrate_max_mm=[14.0, 10.9, 36.7],
        NPTH_diameter_mm=1.72,
        NPTH_centers_yz=[[8.60, 29.35], [8.60, 35.00]],
        sensors=sen,
        pads=pads(head, ["J1", "U1", "U2"], wh),
    ),
    wire=dict(part="55A0111-30-x", nominal_jacket_od_mm=0.61, study_bend_radius_mm=3.05),
)
(r / "geometry.json").write_text(json.dumps(out, indent=2) + "\n")
