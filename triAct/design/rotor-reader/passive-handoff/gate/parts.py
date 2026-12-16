"""Solid models of the positive yoke, two-end lock, dock key and indexed gate actuation."""
from pathlib import Path
from math import sin,cos,pi
import os,sys,hashlib,json
import numpy as np,cadquery as cq
from geometry import *
P=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(P.parent/'transfer-dock'))
# Avoid importing the transfer-dock's own geometry.py when consuming its helpers.
V=cq.Vector
def box(x,y,z,dx,dy,dz): return cq.Solid.makeBox(dx,dy,dz,V(x,y,z))
def cyl(x,y,z,r,l,d=(0,0,1)):return cq.Solid.makeCylinder(r,l,V(x,y,z),V(*d))
def union(*parts):
 s=parts[0]
 for t in parts[1:]:s=s.fuse(t)
 return s.clean()
def bore(s,x,y,z,r,l,d=(0,0,1)):return s.cut(cyl(x,y,z,r,l,d))
def span(p,q,w,z,h):
 p,q=np.array(p),np.array(q);n=q-p;n=np.array([-n[1],n[0]])/np.linalg.norm(n)*w/2
 return cq.Workplane('XY',origin=(0,0,z)).polyline([tuple(p+n),tuple(q+n),tuple(q-n),tuple(p-n)]).close().extrude(h).val()
def cam_track():
    path=[(ROLLER_X-.48,ROLLER_Y+STROKE),(ROLLER_X+CAM_START,ROLLER_Y+STROKE),(ROLLER_X+CAM_END,ROLLER_Y),(ROLLER_X+CAM_EXIT+1.4,ROLLER_Y)]
    q=[cyl(x,y,154.8,.80,2.6) for x,y in path]
    q+=[span(a,b,1.60,154.8,2.6) for a,b in zip(path,path[1:])]
    return union(*q)
def build(vendor):
 rows={}
 def put(code,group,s,label,material):
  rows[code]=dict(group=group,shape=s,label=label,material=material)
 # H-slots have two X exit levels. Only the distal transverse well admits the entire 3.75-mm gate stroke.
 plate=box(-117.10,-102.45,130.0,18.6,2.85,58.0)
 for z in SLOTS:
  for zz in (z,z+3.75):plate=plate.cut(box(-117.70,-101.75,zz-.85,13.61,2.40,1.70))
  plate=plate.cut(box(TX-KEY_WELL_WIDTH/2,-101.75,z-.85,KEY_WELL_WIDTH,2.40,5.45))
 # The center key has 1.60 X width and 1.40 Z height. The square outside tips are fit-gauged.
 # Tension/compression both pass from this yoke to the old integral rotor thrust flanges.
 yoke=union(plate,box(-137.78,-110.8,184.0,41.6,2.25,2.40),
   box(-137.78,-122,184.16,1.35,13.2,1.68),box(-129.60,-122,184.16,1.35,13.2,1.68),
   box(-137.78,-101.5,185.18,48.0,1.9,2.72),box(-132.2,-110.3,185.25,4.0,11.0,2.55),
   box(-104.5,-110.3,185.25,4.0,11.0,2.55),
   box(-122.5,-101.5,178.9,5.0,1.9,8.4),
   box(-99.2,-101.2,185.7,2.2,17.1,2.16),box(-99.2,-85.4,182.25,28.75,1.46,5.52))
 # Fixed round lock passes through the selected hole into a second stationary cheek.
 for z in (180.60,184.35):yoke=bore(yoke,-120.,-102.,z,1.03,3.,(0,1,0))
 pin_slot=union(box(-73.64,-85.75,182.84,1.34,2.3,2.32),cyl(-73.64,-85.75,184.,1.16,2.30,(0,1,0)),cyl(-72.30,-85.75,184.,1.16,2.30,(0,1,0)))
 yoke=yoke.cut(pin_slot)
 for xx in (-137.78,-129.60):yoke=bore(yoke,xx-.1,-121,185,.46,1.6,(1,0,0))
 put('G01','yoke',yoke.clean(),'H-slot lifting yoke and hardened lock plate','stainless')
 for i,(x,d) in enumerate([(-138.03,1),(-127.99,-1)]):
  pin=union(cyl(x,-121,185,.43,3.48,(d,0,0)),cyl(x,-121,185,.77,.29,(d,0,0)))
  roller=cyl(x+1.65*d,-121,185,.78,1.70,(d,0,0)).cut(cyl(x+1.56*d,-121,185,.45,1.90,(d,0,0)))
  put(f'G02{i}','yoke',pin,'Swaged thrust roller axle '+str(i+1),'steel')
  put(f'G03{i}','yoke',roller,'Free-running thrust roller '+str(i+1),'bronze')
 # Comb roller bar seats bolt in both gate end positions; follower positive in both withdrawal directions.
 bolt=union(cyl(-120,-103.10,180.60,.91,20.15,(0,1,0)),box(-120.40,-84.48,130.75,1.70,1.88,52.00))
 for z in SLOTS:
  bolt=union(bolt,span((-119.65,-83.65),(-114,-92),1.75,z-2.18,1.02),cyl(-114,-92,z-2.18,1.14,1.02))
  bolt=bore(bolt,-114,-92,z-2.28,.48,1.26)
 put('G04','bolt',bolt.clean(),'Spring lock bolt and six indexed follower ears','steel')
 for i,z in enumerate(SLOTS,1):
  # Pin end swaged after inserting the free running roller.
  fast=union(cyl(-114,-92,z-2.26,.46,3.19),cyl(-114,-92,z+.90,.77,.24))
  roll=cyl(-114,-92,z-1.13,.68,2.03).cut(cyl(-114,-92,z-1.23,.48,2.24))
  put('G05'+str(i),'bolt',fast,'Actuation follower axle '+str(i),'steel')
  put('G06'+str(i),'bolt',roll,'Cam follower '+str(i),'bronze')
 # Main carrier attaches over the original four captive cassette-side M2 positions.
 # Bracket material includes the two crossbolt bearings, two support bearings for G01 and servo mounting ears.
 frame=union(box(-77.9,-122.05,138.0,18.5,1.8,33.20),box(-77.55,-120.4,139.0,2.5,18.5,32.0),
    box(-125.40,-106.43,173.60,71.0,2.0,2.45),box(-77.55,-110.5,167.5,2.5,8.6,7.8),
    box(-123.0,-103.30,173.6,5.9,1.45,9.0),box(-122.86,-99.26,172.96,5.74,1.85,9.00),
    box(-122.86,-104.65,172.90,5.74,7.02,1.60))
 frame=bore(frame,-120,-105.6,180.60,.96,8.8,(0,1,0))
 # Fixed guide stubs support rectangular yoke around both end positions.
 for x in (-104.7,-94.0):
  frame=union(frame,box(x-1.75,-108.,173.8,3.5,3.3,1.9),cyl(x,-106.32,174.50,1.03,14.50))
  sleeve=cyl(x,-106.32,184.65,1.59,3.00).cut(cyl(x,-106.32,184.53,1.08,3.26))
  bridge=box(x-1.0,-106.40,185.22,2.0,5.65,2.08)
  yoke=union(rows['G01']['shape'],bridge,sleeve);yoke=bore(yoke,x,-106.32,184.30,1.08,4.0);rows['G01']['shape']=yoke
 # Spring biases the bolt toward LOCK; a slotted jaw key drives it positively in either direction during travel.
 frame=union(frame,box(-140.24,-107.42,173.90,19.5,2.02,1.88),box(-140.24,-107.42,174.0,2.06,2.02,17.6),box(-140.24,-107.42,189.52,17.18,3.05,2.05),box(-125.2,-105.4,189.5,2.16,31.14,2.1),box(-125.2,-75.96,171.1,7.0,2.00,20.50))
 frame=bore(frame,-120,-76.18,176.9,.69,2.55,(0,1,0))
 spring_rod=cyl(-120,-83.9,176.9,.55,12.2,(0,1,0));put('G07','bolt',spring_rod,'Return spring guide pin','steel')
 for x in (-85.59,-56.99):
  ear=box(x-1.98,-101.07,179.15,3.96,1.56,6.05)
  ear=bore(ear,x,-101.23,182.125,.78,2.06,(0,1,0));frame=union(frame,ear,box(x-1.95,-106.15,174.3,3.90,6.38,2.08),box(x-1.95,-101.07,174.4,3.90,1.56,5.05))
  screw=union(cyl(x,-101.14,182.125,.74,3.12,(0,1,0)),cyl(x,-98.06,182.125,1.43,1.27,(0,1,0)))
  put('G08'+str(int(-x)),'fixed',screw,'Servo lug M1.6 screw '+str(x),'steel')
 for i,(x,z) in enumerate([(x,z) for x in (-76.5,-62.) for z in (142.6,168.)],1):
  frame=bore(frame,x,-122.35,z,1.10,2.45,(0,1,0));frame=frame.cut(cq.Solid.makeCone(1.02,1.85,.83,V(x,-121.07,z),V(0,1,0)))
  screw=union(cyl(x,-127.90,z,.96,6.90,(0,1,0)),cq.Solid.makeCone(.99,1.78,.78,V(x,-121.1,z),V(0,1,0)))
  put('G09'+str(i),'fixed',screw,'Revised cheek clamp M2 '+str(i),'steel')
 old_frame=cq.importers.importStep(str(P.parent/'first-pickup/cad/F07.step')).val()
 frame=union(frame,old_frame)
 put('G10','fixed',frame,'Servo and bolt bracket','aluminium')
 # Traveling folded channel fixed to the actual side of the long jaw cantilever.
 root=union(box(-205.5,-137.50,158.0,16.,2.40,5.08),
    box(-205.5,-135.3,158.00,8.0,41.45,3.60),box(-205.5,-98.2,155.02,87.0,2.45,5.5),
    box(-205.5,-98.22,159.4,87.0,5.92,1.1),box(-205.5,-94.46,155.0,87.0,2.12,5.5))
 # Nose and support are on opposite faces of the vertical H plate. A rectangular cross-key bears on both lands.
 island=union(box(-119.00,-98.03,155.30,14.80,2.16,1.40),box(TX-PRIMARY_KEY_WIDTH/2,-101.49,TZ-.70,PRIMARY_KEY_WIDTH,4.30,1.40))
 root=union(root,island)
 # The cam is attached by one solid bridge at the left end, leaving its east entrance completely open.
 cam=box(ROLLER_X-3.10,-93.62,155.32,10.10,6.93,1.36).cut(cam_track())
 root=union(root,cam,box(ROLLER_X-5.10,-95.25,155.32,3.80,7.05,1.36))
 for i,x in enumerate((-202.50,-192.25),1):
  root=bore(root,x,-138,160.55,1.06,3.30,(0,1,0))
  screw=union(cyl(x,-142.0,160.55,.96,7.1,(0,1,0)),cyl(x,-135.12,160.55,1.72,1.40,(0,1,0)))
  put('G11'+str(i),'head',screw,'Carriage key M2 screw '+str(i),'steel')
 root=root.cut(box(-128.,-99.1,157.45,12.0,2.60,3.76)).clean()
 put('G12','head',root,'Formed carriage key and captive cam','stainless')
 # Reuse the purchased cross horn and its actual western 1.0-mm factory hole.
 imported=cq.importers.importStep(str(vendor)).val().Solids()
 for j,part in enumerate(imported):
  put('S'+str(j),'horn' if j in (3,8,9) else 'fixed',part.translate(SERVO),'HS-5055MG component '+str(j),'servo' if j<3 else 'steel')
 x,y,z=SERVO
 crank=union(cyl(x-1.35,y+23.56,z+1.09,.48,6.22,(0,1,0)),cyl(x-1.35,y+24.68,z+1.09,1.08,3.33,(0,1,0)),cyl(x-1.35,y+29.40,z+1.09,1.52,.47,(0,1,0)))
 put('G13','horn',crank,'Shouldered horn pin and retaining head','steel')
 # Integral extension of the actual rotating shaft. A satin bright metrology
 # ring moves with the teeth and is observed radially against blackened steel.
 stem=union(cyl(-133,-121,186.71,1.45,4.18),cyl(-133,-121,187.14,3.95,3.55))
 put('G15','rotor',stem,'Integral rotor target boss blackened','steel')
 ring=cyl(-133,-121,189.375,4.85,1.00).cut(cyl(-133,-121,189.30,3.93,1.17))
 put('G16','rotor',ring,'Continuous bright 1 mm ring','stainless')
 from phase_guide import add as guide_phase
 guide_phase(rows,put,box,cyl,union)
 from jaw_interlock import add as add_interlock
 add_interlock(rows,put,box,cyl,union,bore)
 from optics import add_readers
 add_readers(rows,put,box,cyl,union,bore)
 rows['G10']['shape']=rows['G10']['shape'].cut(box(-138.05,-105.12,171.10,14.93,3.52,6.35)).clean()
 return rows

def export():
 vendor=Path(os.environ['HANDOFF_SERVO_STEP']);assert hashlib.sha256(vendor.read_bytes()).hexdigest()==SHA_VENDOR
 rows=build(vendor);meta={};mesh={};folder=P/'cad'
 for code,row in rows.items():
  s=row.pop('shape');assert s.isValid() and len(s.Solids())==1,(code,len(s.Solids()))
  vs,fs=s.tessellate(.018,.13);mesh[code+'v']=np.asarray([p.toTuple() for p in vs]);mesh[code+'f']=np.asarray(fs,dtype='int32')
  meta[code]={**row,'volume_mm3':s.Volume()}
  if code.startswith('G') or code=='W50':cq.exporters.export(s,str(folder/(code+'.step')))
 shaft=cq.importers.importStep(str(P.parent/'first-pickup/cad/F06.step')).val()
 # Set back the working upper blade faces by 0.150 mm to preserve a
 # meaningful positive seated gap even at adverse yaw and key wear.
 for z in SLOTS:
  shaft=shaft.cut(box(-118.40,-135.59,z-1.13,.79,1.61,1.93))
  shaft=union(shaft,box(CASSETTE_CENTER_X+CLOSED_TOOTH_INBOARD_X-.60,-135.55,z-1.85,.60,1.50,2.45))
 assert shaft.isValid() and len(shaft.Solids())==1
 revised=union(shaft,cq.importers.importStep(str(folder/'G15.step')).val(),cq.importers.importStep(str(folder/'G16.step')).val())
 assert revised.isValid() and len(revised.Solids())==1
 cq.exporters.export(revised,str(folder/'G18-revised-complete-shutter.step'))
 # Keep its two surface finishes separately editable in Blender without any
 # double volume. The physical shop part remains the single G18 STEP.
 ring=cq.importers.importStep(str(folder/'G16.step')).val()
 base=revised.cut(ring).clean();vs,fs=base.tessellate(.018,.12)
 mesh['R0v']=np.asarray([p.toTuple() for p in vs]);mesh['R0f']=np.asarray(fs,dtype='int32')
 (folder/'gate-index.json').write_text(json.dumps(meta,indent=2)+'\n');np.savez_compressed(folder/'gate-mesh.npz',**mesh)
if __name__=='__main__':export()
