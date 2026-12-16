"""Full instrument millimetres. Board u,v come directly from KiCad, measured from upper-left."""
import json
from pathlib import Path
P=Path(__file__).resolve().parent
data=json.loads((P/"review/kicad-datums.json").read_text())
PCB_Z=177.
def xyz(u,v,z=PCB_Z):
    return [288.-u,-23.+v,z]
def interfaces():
    roles=("4x","10x","40x","phase","seat")
    result={}
    for i,role in enumerate(roles,1):
        ref=f"J{i}"; pads=data["parts"][ref]["pads"];row=xyz(pads[0]["x"],pads[0]["y"])[1]
        result[ref]=dict(identity=role, mating_axis=[0,0,1],unplug_stroke_mm=8.,
                         contacts=[dict(pin=int(p["pin"]),net=p["net"],xyz=xyz(p["x"],p["y"],185.)) for p in pads],
                         tie_slots_xy_mm=[[205.75,row-3.7],[205.75,row+3.7]],tie_slot_size_xy_mm=[5.5,2.1],tie_shelf_z_mm=[189.8,191.5],west_exit_xyz=[201.,row,195.],outward=[-1,0,0],exit_clear_width_y_mm=7.,exit_clear_height_z_mm=7.,
                         service="Disconnect host USB and release bundle restraints before an 8 mm upward housing pull with cover removed.")
    return dict(pcb_sha256=data["sha256"],coordinates="world XYZ mm",top_board_face_z_mm=PCB_Z,headers=result,
                nominal_lead_centre_assumption="Each seated wire is coaxial with the documented PCB pin XY at the top of the mated 8 mm PH housing. Inspect finished crimp lay and housing asymmetry.")
if __name__=="__main__":
    (P/"review/harness-interface.json").write_text(json.dumps(interfaces(),indent=2)+"\n")
