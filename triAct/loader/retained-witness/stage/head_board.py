"""SW1 narrow-west sensor board. Optical center at (0,0) in board coordinates."""
from pathlib import Path
import json,shutil
import pcbnew as k
P=Path(__file__).resolve().parent
parent=P.parent
def pt(x,y):return k.VECTOR2I(k.FromMM(100+x),k.FromMM(80+y))
board=k.BOARD()
board.GetDesignSettings().SetBoardThickness(k.FromMM(.6))
nets={}
for name in ('HRET','SENSE','LED_A','LED_K'):
    net=k.NETINFO_ITEM(board,name);board.Add(net);nets[name]=net
def device(name,ref,net_names,x=0,back=False):
    lib='Stage' if name=='StageLand' else 'Witness'
    folder=P/'Stage.pretty' if lib=='Stage' else parent/'Witness.pretty'
    obj=k.FootprintLoad(str(folder),name)
    obj.SetFPID(k.LIB_ID(lib,name));obj.SetReference(ref);obj.SetPosition(pt(x,0));board.Add(obj)
    if back:obj.Flip(pt(x,0),k.FLIP_DIRECTION_TOP_BOTTOM)
    for t in (obj.Reference(),obj.Value()):t.SetVisible(False)
    for pad in obj.Pads():pad.SetNet(nets[net_names[int(pad.GetNumber())-1]])
    return {int(v.GetNumber()):v.GetPosition() for v in obj.Pads()}
def track(a,b,layer,net):
    if a==b:return
    tr=k.PCB_TRACK(board);tr.SetStart(a);tr.SetEnd(b);tr.SetWidth(k.FromMM(.18));tr.SetLayer(layer);tr.SetNet(nets[net]);board.Add(tr)
land=P/'Stage.pretty';land.mkdir(exist_ok=True)
pads=[(-.79,.78),(-.79,-.78),(1.40,.78),(1.40,-.78)]
(land/'StageLand.kicad_mod').write_text('(footprint "StageLand" (version 20240108)(generator pcbnew)(layer "F.Cu")(attr smd)'+''.join(f'(pad "{i}" smd rect (at {x} {y})(size .78 .78)(layers "F.Cu" "F.Mask"))' for i,(x,y) in enumerate(pads,1))+')\n')
(P/'fp-lib-table').write_text('(fp_lib_table (version 7)(lib (name "Witness")(type "KiCad")(uri "${KIPRJMOD}/../Witness.pretty")(options "")(descr "Common sensor and EOL"))(lib (name "Stage")(type "KiCad")(uri "${KIPRJMOD}/Stage.pretty")(options "")(descr "Stage solder lands")))\n')
n=list(nets);u=device('VCNT2020','Q1',n);r=device('EOL0402','R1',['SENSE','HRET'],.15,True);w=device('StageLand','J1',n,back=True)
for i,net in enumerate(n,1):
    t=w[i]
    via=k.PCB_VIA(board);via.SetPosition(t);via.SetWidth(k.FromMM(.50));via.SetDrill(k.FromMM(.25));via.SetNet(nets[net]);board.Add(via)
    track(u[i],t,k.F_Cu,net)
    if i<3:track(t,r[3-i],k.B_Cu,net)
corners=[(-1.44,-1.70),(2.76,-1.70),(2.76,1.70),(-1.44,1.70)]
for i,a in enumerate(corners):
    g=k.PCB_SHAPE();g.SetShape(k.SHAPE_T_SEGMENT);g.SetStart(pt(*a));g.SetEnd(pt(*corners[(i+1)%4]));g.SetLayer(k.Edge_Cuts);g.SetWidth(k.FromMM(.05));board.Add(g)
k.SaveBoard(str(P/'stage-head.kicad_pcb'),board)
shutil.copyfile(parent/'sensor-head.kicad_pro',P/'stage-head.kicad_pro')
