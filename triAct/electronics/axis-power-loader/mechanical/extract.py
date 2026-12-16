"""Read the routed AX09 courtyards and actual mounting/connector pads."""
import importlib.util,json
from pathlib import Path
BASE=Path(__file__).resolve().parents[1]
source=BASE.parents[1]/'design/loader-tray/export_boards.py'
spec=importlib.util.spec_from_file_location('tray_pcb',source)
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
geometry=mod.extract(BASE/'axis-power-loader.kicad_pcb')
import pcbnew as k
board=k.LoadBoard(str(BASE/'axis-power-loader.kicad_pcb'))
for fp in board.GetFootprints():
    fab_layer=k.B_Fab if fp.GetLayer()==k.B_Cu else k.F_Fab
    artwork=[item.GetBoundingBox() for item in fp.GraphicalItems() if isinstance(item,k.PCB_SHAPE) and item.GetLayer()==fab_layer]
    if artwork:
        xmin=min(b.GetLeft() for b in artwork)/1e6-100; xmax=max(b.GetRight() for b in artwork)/1e6-100
        ymin=min(b.GetTop() for b in artwork)/1e6-80; ymax=max(b.GetBottom() for b in artwork)/1e6-80
        geometry['parts'][fp.GetReference()]['fabrication_body_mm']=[[xmin,ymin],[xmax,ymax]]
    leads=[]
    for pad in fp.Pads():
        if pad.GetAttribute()!=k.PAD_ATTRIB_PTH or not fp.GetAttributes()&k.FP_THROUGH_HOLE:continue
        v=pad.GetPosition()
        leads.append(dict(pin=pad.GetNumber(),center=[round(v.x/1e6-100,5),round(v.y/1e6-80,5)],radius_mm=min(.40,pad.GetDrillSize().x/2e6)))
    geometry['parts'][fp.GetReference()]['leads']=leads
(BASE/'mechanical'/'board.json').write_text(json.dumps(geometry,separators=(',',':'))+'\n')
