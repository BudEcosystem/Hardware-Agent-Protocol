"""Check the saved, populated carrier registration using KiCad 9 pcbnew."""
import hashlib
import json
import math
from pathlib import Path

import pcbnew as k

BASE = Path(__file__).resolve().parent
CARRIER = BASE / "hub-controller.kicad_pcb"
INTERFACE = BASE.parent / "hub-interface/hub-interface.kicad_pcb"


def xy(obj):
    point = obj.GetPosition()
    return point.x / 1e6, point.y / 1e6


def check():
    carrier, field = [k.LoadBoard(str(path)) for path in (CARRIER, INTERFACE)]
    delta = (55.0, 14.5)
    def error(a, b):
        return math.dist(xy(a), tuple(axis + offset for axis,offset in zip(xy(b),delta)))
    def foot(board, ref):
        return next(f for f in board.GetFootprints() if f.GetReference()==ref)
    a, b = foot(carrier,"J20"),foot(field,"J2")
    assert (a.GetLayer(),b.GetLayer()) == (k.F_Cu,k.B_Cu)
    errors=[]
    for n in range(1,45):
        pa,pb = a.FindPadByNumber(str(n)),b.FindPadByNumber(str(n))
        errors.append(error(pa,pb))
        assert pa.GetNetname()==pb.GetNetname(), n
    for carrier_ref,field_ref in (("H5","H1"),("H6","H2")):
        pc,pf=[list(f.Pads())[0] for f in (foot(carrier,carrier_ref),foot(field,field_ref))]
        assert pc.GetDrillSize().x==pf.GetDrillSize().x==2700000
        errors.append(error(pc,pf))
    assert max(errors)<1e-5, max(errors)
    edges=[e.GetStart() for e in carrier.GetDrawings() if e.GetLayer()==k.Edge_Cuts]
    assert [max(getattr(p,a) for p in edges)-min(getattr(p,a) for p in edges) for a in ("x","y")]==[178000000,128000000]
    assert carrier.GetCopperLayerCount()==4
    assert {z.GetNetname() for z in carrier.Zones()}=={"/PGND","/P12"}
    # Pocket at the nominal passive-board outline only. Mount standoffs set the separation.
    pocket=(155.,94.7,219.,119.7)
    nearest=float("inf")
    for ref in [f"J{i}" for i in [*range(1,9),*range(11,19)]]:
        box=foot(carrier,ref).GetBoundingBox(False,False)
        gap=math.hypot(max(0,box.GetLeft()/1e6-pocket[2],pocket[0]-box.GetRight()/1e6),
                       max(0,box.GetTop()/1e6-pocket[3],pocket[1]-box.GetBottom()/1e6))
        nearest=min(nearest,gap)
    assert nearest>0
    copper={}
    for tr in carrier.GetTracks():
        net=tr.GetNetname().lstrip("/")
        if net in {"SUPPLY_IN","VIN_FUSED","P12","L12_RAW","L_PROT","L_MOTION","L_GND"}:
            info=copper.setdefault(net,{"max_width_mm":0.,"vias_at_least_0.4mm_drill":0})
            if isinstance(tr,k.PCB_VIA):
                info["vias_at_least_0.4mm_drill"]+=int(tr.GetDrillValue()>=400000)
            else:
                info["max_width_mm"]=max(info["max_width_mm"],tr.GetWidth()/1e6)
    assert copper["P12"]["vias_at_least_0.4mm_drill"]>=4
    assert min(copper[n]["max_width_mm"] for n in ("SUPPLY_IN","VIN_FUSED","P12"))>=2
    assert min(copper[n]["max_width_mm"] for n in ("L12_RAW","L_PROT","L_MOTION","L_GND"))>=1
    def padpoint(ref,pin):
        return foot(carrier,ref).FindPadByNumber(str(pin)).GetPosition()
    def corridor(net,source,targets,width):
        zone=next(z for z in carrier.Zones() if z.GetNetname()=="/"+net and z.GetLayer()==k.In1_Cu)
        paths=k.SHAPE_POLY_SET(zone.GetFilledPolysList(k.In1_Cu))
        paths.Unfracture()
        paths.Deflate(k.FromMM(width/2),k.CORNER_STRATEGY_ROUND_ALL_CORNERS,2000)
        component=[i for i in range(paths.OutlineCount()) if paths.Contains(source,i)]
        assert all(any(paths.Contains(target,i) for i in component) for target in targets), (net,width)
    for net,pin,source in (("P12",1,padpoint("RS1",2)+k.VECTOR2I(1150000,-600000)),
                           ("PGND",2,padpoint("J21",2))):
        corridor(net,source,[padpoint("J22",pin)],2.0)
        corridor(net,source,[padpoint(f"J{i}",pin) for i in range(1,9)],1.2)
    return {"source_sha256":{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (CARRIER,INTERFACE)},
            "outline_mm":[178,128],"copper_layers":4,"44_pin_order_and_net_names_verified":True,
            "two_dowel_holes_diameter_mm":2.7,"maximum_pin_and_hole_registration_error_mm":max(errors),
            "nearest_axis_header_to_passive_board_outline_mm":round(nearest,3),"minimum_continuous_filled_copper_corridor_mm":{"J22_feed_and_return":2.0,"eight_channel_feed_and_return":1.2},"power_copper":copper}

if __name__=="__main__":
    print(json.dumps(check(),indent=2))
