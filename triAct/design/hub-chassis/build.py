"""Build the print-oriented hub chassis from actual KiCad contours. Blender 4.5, millimetres."""
import argparse
import hashlib
import importlib.util
import json
import math
import sys
from pathlib import Path
import bpy
import numpy as np
from mathutils import Matrix,Vector
from mathutils.bvhtree import BVHTree

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('motor_helpers',HERE.parent/'motor-fit/build.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--out',type=Path,default=HERE/'review');ap.add_argument('--geometry-only',action='store_true')
args=ap.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else []);out=args.out.resolve();out.mkdir(exist_ok=True,parents=True)
data=json.loads((HERE/'board-datums.json').read_text());bpy.ops.wm.read_factory_settings(use_empty=True)
scene=bpy.context.scene;scene.unit_settings.system='METRIC';scene.unit_settings.scale_length=.001
def col(name):
 c=bpy.data.collections.new(name);scene.collection.children.link(c);return c
case=col('01  Printed chassis and service fasteners');boards=col('02  Actual PCB component envelopes');power=col('03  Converter and wiring terminals');panel=col('04  Controls and interfaces');rack=col('05  Removable card rack');wires=col('06  Service harnesses');art=col('07  Legends');presentation=col('08  Studio')
def mat(name,color,metal=0,rough=.36):
 a=bpy.data.materials.new(name);a.diffuse_color=(*color,1);a.use_nodes=True
 bs=a.node_tree.nodes.get('Principled BSDF');bs.inputs['Base Color'].default_value=(*color,1);bs.inputs['Metallic'].default_value=metal;bs.inputs['Roughness'].default_value=rough;return a
cream=mat('Warm pearl • satin mineral',(.80,.815,.78),.12,.28);graphite=mat('Graphite • moulded base',(.032,.049,.056),.20,.32);black=mat('Soft black',(.011,.018,.020),.05,.42);steel=mat('Satin stainless',(.55,.61,.62),.74,.24);darksteel=mat('Dark stainless',(.24,.31,.34),.67,.27);copper=mat('Connector gold',(.65,.45,.17),.79,.23)
red=mat('Signal vermilion',(.77,.069,.032),.05,.26);green=mat('ARM green',(.036,.25,.18),.08,.30);pcb=mat('FR4 • evergreen mask',(.031,.15,.10),.09,.3);ivory=mat('Connector thermoplastic',(.85,.83,.72),.0,.4);ink=mat('Graphite lettering',(.027,.047,.052),.12,.3);white=mat('Warm white marking',(.91,.92,.89),.04,.4);yellow=mat('STOP backing',(.97,.64,.065),.07,.31)
printables={};obstacles=[];ends={};sections={}
def setobj(o,c,material):
 for old in list(o.users_collection):old.objects.unlink(o)
 c.objects.link(o);o.data.materials.append(material);return o
def rounded(w,h,r,n=10):
 pts=[]
 for cx,cy,ang in ((w/2-r,h/2-r,0),(-w/2+r,h/2-r,90),(-w/2+r,-h/2+r,180),(w/2-r,-h/2+r,270)):
  for i in range(n+1):
   a=math.radians(ang+90*i/n);pts.append((cx+r*math.cos(a),cy+r*math.sin(a)))
 return pts
def zsolid(name,cx,cy,w,d,r,lo,hi,cl,ma):
 return setobj(m.extrusion(name,[(cx+x,cy+y) for x,y in rounded(w,d,r)],lo,hi),cl,ma)
def box(name,x0,x1,y0,y1,z0,z1,cl,ma):
 return setobj(m.extrusion(name,[(x0,y0),(x1,y0),(x1,y1),(x0,y1)],z0,z1),cl,ma)
def cyl(name,a,b,r,cl,ma,n=40):
 a=np.array(a,dtype=float);b=np.array(b,dtype=float);v=b-a;d=float(np.linalg.norm(v))
 bpy.ops.mesh.primitive_cylinder_add(vertices=n,radius=r,depth=d,location=(a+b)/2)
 o=bpy.context.object;o.name=name;o.rotation_euler=Vector(v).to_track_quat('Z','Y').to_euler();return setobj(o,cl,ma)
def cut(obj,cutter):return m.boolean(obj,cutter,'DIFFERENCE')
def union(obj,other):return m.boolean(obj,other,'UNION')
def hole(obj,a,b,r,n=40):cut(obj,cyl('tool',a,b,r,case,black,n))
def recess(name,xc,zc,shape,yl,yh,cl,ma):
 o=m.extrusion(name,[(xc+x,zc+z) for x,z in shape],-yh,-yl);o.data.transform(Matrix.Rotation(math.pi/2,4,'X'));return setobj(o,cl,ma)
def rr(name,xc,zc,w,h,r,yl,yh,cl,ma):return recess(name,xc,zc,rounded(w,h,r),yl,yh,cl,ma)
def bevel(o,w=.6):
 mod=o.modifiers.new('Manufactured edge radius','BEVEL');mod.width=w;mod.segments=3;mod.limit_method='ANGLE'
 norm=o.modifiers.new('Planar normals','WEIGHTED_NORMAL');norm.keep_sharp=True;return o
def obstacle(o,t='hardware'):
 o['obstacle_class']=t;obstacles.append(o);return o
def printed(key,o):
 o['print_part']=key;printables[key]=o;return obstacle(o,'enclosure')
def text(txt,location,size,ma,normal='front',align='CENTER'):
 curve=bpy.data.curves.new('Legend','FONT');curve.body=txt;curve.align_x=align;curve.align_y='CENTER';curve.size=size;curve.space_character=1.06;curve.extrude=.015
 o=bpy.data.objects.new(txt,curve);art.objects.link(o);o.location=location;o.rotation_euler=({'front':(math.pi/2,0,0),'rear':(math.pi/2,0,math.pi),'top':(0,0,0)})[normal];o.data.materials.append(ma);return o
def bounds(o):
 v=[o.matrix_world@Vector(w) for w in o.bound_box];v=np.array(v);return [v.min(0).tolist(),v.max(0).tolist()]
def screw(name,axis,center,r=2.75):
 x,y,z=center;d=np.array(axis);p=np.array(center);o=cyl(name,p,p+d*1.45,r,case,darksteel)
 cut(o,cyl('hex socket',p+d*.62,p+d*1.65,r*.49,case,black,6));return o
# Dark load-bearing tray and removable pearl U-cover. Top has no cables and lifts vertically.
base=printed('base-tray',zsolid('01 | Graphite base tray',0,0,216,176,13,4,25,case,graphite))
cut(base,zsolid('tray interior',0,0,209.8,169.8,10,8,26,case,black))
cover=printed('upper-cover',zsolid('02 | Lift-off service cover',0,0,216,176,13,25.40,164,case,cream))
cut(cover,box('U-cover clear opening',-104.8,104.8,-92,92,24,160.7,case,black))
# Side ventilation sits behind the front shoulder, under a thick continuous rim.
for x in (-106.5,106.5):
 for j in range(13):
  y=-44+j*7.
  tool=zsolid('slotted vent cutter',x,y,12,3.1,1.5,56,87,case,black);cut(cover,tool)
posts={}
for x in (-98,98):
 for y in (-73,73):
  hole(base,(x,y,3),(x,y,9),1.72); hole(cover,(x,y,159),(x,y,165),1.75)
  hole(cover,(x,y,162.8),(x,y,165),3.35)
  post=obstacle(cyl('Chassis | M3 tapped aluminium cover post',(x,y,8),(x,y,160.65),4.05,case,darksteel),'post')
  posts[x,y]=post
  for zz in (30.6,150.3):hole(post,(x+(-1 if x>0 else 1)*4.6,y,zz),(x+(-1 if x>0 else 1)*.7,y,zz),1.03)
  screw('Cover | recessed M3 socket',(0,0,1),(x,y,162.7))
for x in (-87,87):
 for y in (-68,68):
  cyl('Elastomer foot',(x,y,0),(x,y,4.15),6.8,case,black)
# Shallow ledges accept the panel feet without solid interference.
for sg in (-1,1):
 cut(base,box('fixed panel seat',-102.15,102.15,min(sg*84.45,sg*87.35),max(sg*84.45,sg*87.35),24.18,25.4,case,black))
# Fixed panels align with the U-cover and remain wired during lid removal.
front=printed('control-panel',rr('03 | Operator panel',0,92.3,204.0,136.,7.2,-87.2,-84.60,case,cream))
back=printed('rear-panel',rr('04 | Fixed rear bulkhead',0,92.3,204.0,136.,7.2,84.6,87.2,case,graphite))
for p in (front,back):
 for x in (-94,94):
  for z in (30.6,150.3):hole(p,(x,-90 if p==front else 83,z),(x,-83 if p==front else 89,z),1.7)
for x in (-94,94):
 for z in (30.6,150.3):
  for sign,p in [(-1,front),(1,back)]:
   # Anchor each fixed panel to the full-height column through a saddle and M3 nut.
   y=sign*80.; postx=98*(1 if x>0 else -1)
   bracket=printed(f'panel-cleat-{int(x)}-{int(z)}-{sign}',box('Panel | column saddle',min(x,postx)-4.1,max(x,postx)+4.1,min(sign*68.7,sign*84.55)-.02,max(sign*68.7,sign*84.55)+.02,z-3.7,z+3.7,case,graphite))
   hole(bracket,(postx,sign*73,z-4),(postx,sign*73,z+4),4.11)
   side=1 if postx<0 else -1
   hole(bracket,(postx+side*3.2,sign*73,z),(postx+side*9.,sign*73,z),1.34)
   screw('Saddle | radial M2.5',(side,0,0),(postx+side*8.1,sign*73,z),1.95)
   hole(bracket,(x,sign*78,z),(x,sign*85,z),1.40)
   screw('Panel | M3 socket',(0,sign,0),(x,sign*87.24,z),2.5)
# Geometric D profile uses NorComp's rear-mount cutout dimensions, with two Ø3.05 holes.
center_x,center_z=2.,123.
def dprofile(w,h,r):
 y=h/2; x=w/2; delta=math.tan(math.radians(10))*(h-2*r)
 pts=[]
 for cx,cy,a0,arc in [(x-r,y-r,0,90),(-x+r,y-r,90,90),(-x+r+delta,-y+r,180,90),(x-r-delta,-y+r,270,90)]:
  for i in range(12):
   a=math.radians(a0+arc*i/11);pts.append((cx+r*math.cos(a),cy+r*math.sin(a)))
 return pts
cut(back,rr('rear service pocket',center_x,center_z-1.75,78,26.5,3,83,89,case,black))
# A 1.50 mm flange panel is supported on the well rim, removable after removing four M2.5 screws.
well=printed('hd44-well',rr('05 | Recessed HD44 well',center_x,center_z-1.75,81,29.5,3.8,69.5,85.25,case,graphite))
cut(well,rr('well throat',center_x,center_z-1.75,76.5,25.0,2,68,86,case,black))
plate=printed('hd44-panel',rr('06 | Thin HD44 flange insert',center_x,center_z-1.75,81,29.5,3.8,68.0,69.5,case,graphite))
cut(plate,recess('D cutout',center_x,center_z,dprofile(42.52,10.67,2.51),67.5,70.,case,black))
for x in (-23.52,23.52):hole(plate,(center_x+x,67,center_z),(center_x+x,70,center_z),1.525)
for dx in (-37.8,37.8):
 for dz in (-13.6,10.1):
  union(plate,cyl('insert post',(center_x+dx,64.5,center_z+dz),(center_x+dx,68.2,center_z+dz),2.60,case,graphite))
  hole(plate,(center_x+dx,64,center_z+dz),(center_x+dx,70.5,center_z+dz),1.05)
# Six-pole EXT sits outside the pocket, so its rear termination clears the carrier and daughter.
ex=60.;ez=center_z
profile=[(max(-8.55,min(8.55,9.05*math.cos(i*math.tau/96))),9.05*math.sin(i*math.tau/96)) for i in range(96)]
cut(back,recess('EXT anti-rotation flats',ex,ez,profile,83,89,case,black))
ext=obstacle(cyl('EXT | binder 09 0124 00 06 body',(ex,66.5,ez),(ex,94.3,ez),8.0,panel,darksteel),'ext')
cyl('EXT | retaining nut',(ex,82.2,ez),(ex,84.6,ez),11.45,panel,steel,6)
cyl('EXT | mating rim',(ex,87.2,ez),(ex,89.8,ez),10,panel,steel)
cyl('EXT | keyed insulator',(ex,92.9,ez),(ex,94.4,ez),6.4,panel,black)
for i in range(6):
 a=math.radians(i*60+15);cyl('EXT | solder socket '+str(i+1),(ex+3.3*math.cos(a),94.35,ez+3.3*math.sin(a)),(ex+3.3*math.cos(a),94.46,ez+3.3*math.sin(a)),.56,panel,copper,20)
# The physical 12 V inlet uses the central positive 2.1 mm pin of the original 5 A adapter.
dcx,dcz=-84.,74.
hole(back,(dcx,83,dcz),(dcx,88.6,dcz),4.00)
dc=obstacle(cyl('Supply | Switchcraft 721A capsule',(dcx,68,dcz),(dcx,90.2,dcz),5.7,panel,black),'dc')
cyl('Supply | hex locknut',(dcx,87.25,dcz),(dcx,89,dcz),6.7,panel,steel,6)
cyl('Supply | black socket face',(dcx,88.95,dcz),(dcx,90.25,dcz),4.05,panel,black)
cyl('Supply | positive center pin',(dcx,90.20,dcz),(dcx,90.49,dcz),1.05,panel,steel)
# Host bulkhead accepts the Pico USB lead. Camera retains its separate host USB3 cable.
ux,uz=86.,50.
cut(back,rr('Host cable service window',ux,uz,22.5,11.9,2.,83.5,88,case,black))
for i,sign in enumerate((-1,1)):
 x=ux+sign*13.;z=uz+sign*3.75
 hole(back,(x,83.5,z),(x,88.6,z),1.55)
 half=printed('host-gland-'+('upper' if sign>0 else 'lower'),box('HOST | split cable clamp',ux-16.0,ux+16.,87.22,93.62,uz+(0 if sign>0 else -7.3),uz+(7.3 if sign>0 else 0),panel,graphite))
 union(half,box('gland locating shoulder',ux-10.,ux+10.,84.15,87.36,uz+(0 if sign>0 else -5.65),uz+(5.65 if sign>0 else 0),panel,graphite))
 hole(half,(ux,83.2,uz),(ux,94.2,uz),1.72)
 hole(half,(x,83.1,z),(x,94.2,z),1.60)
 for xx in (ux-7,ux+7):
  hole(half,(xx,90.6,uz-8),(xx,90.6,uz+8),1.34 if sign>0 else 1.04)
 screw('HOST | split gland mount',(0,1,0),(x,93.62,z),2.35)
# Continuous USB lead passes a split gland. Both connector shells stay intact during assembly.
cyl('HOST | captured USB jacket',(ux,83.55,uz),(ux,94.5,uz),1.75,panel,black)
# Separate front controls have qualified contact families and genuine through-panel holes.
for x,kind in [(10.,'ARM'),(62.,'STOP')]:
 hole(front,(x,-88.5,132),(x,-83.2,132),11.25)
 if kind=='STOP':hole(front,(x,-85.55,132),(x,-83.2,132),19.6)
 body=obstacle(box('Operator | '+kind+' terminal envelope',x-14,x+14,-84.4,-28.5,117,147,panel,black),'switch')
 cyl(kind+' | bezel stem',(x,-89.5,132),(x,-83.5,132),10.9,panel,darksteel)
 if kind=='STOP':
  cyl('STOP | yellow escutcheon',(x,-88.5,132),(x,-87.2,132),25,panel,yellow)
  cyl('STOP | black collar',(x,-92,132),(x,-88.5,132),16,panel,black)
  cyl('STOP | mushroom neck',(x,-102,132),(x,-92,132),10.7,panel,red)
  bevel(cyl('STOP | turn-to-release mushroom',(x,-114.5,132),(x,-100.5,132),20,panel,red,80),2.0)
 else:
  bevel(cyl('ARM | bezel',(x,-91.5,132),(x,-87.2,132),15,panel,steel,72),.65)
  bevel(cyl('ARM | momentary pushbutton',(x,-92.3,132),(x,-91.45,132),12,panel,green,64),.35)
for x in range(-76,-19,4):
 cut(front,rr('intake slit',x,56,1.75,18,0.85,-88,-83.7,case,black))
for x in range(-73,75,5):
 cut(back,rr('exhaust slit',x,48,2.,23.,.99,83.5,88.5,case,black))
text('TriAct',(-75,-87.31,113),15.5,ink,align='LEFT')
text('MICROSCOPE CONTROLLER',(-74.5,-87.32,97),3.1,ink,align='LEFT')
text('ARM',(10,-87.33,106),4.1,ink);text('STOP',(62,-87.33,101),4.1,ink)
text('MICROSCOPE',(2,87.24,145),3.2,white,'rear');text('LOADER',(60,87.24,145),3.2,white,'rear');text('12 V',(dcx,87.25,85),3.0,white,'rear');text('HOST',(ux,87.25,72),3.0,white,'rear')
# Back-and-well print as one upright through-pocket. Four corner ears carry the independent flange insert.
for dx in (-37.8,37.8):
 for dz in (-13.6,10.1):
  ear=box('well ear',center_x+dx-2.7,center_x+dx+2.7,69.5,85.4,center_z+dz-2.7,center_z+dz+2.7,case,graphite)
  union(well,ear)
  hole(well,(center_x+dx,69.1,center_z+dz),(center_x+dx,86.,center_z+dz),1.36)
  screw('HD44 insert | M2.5',(0,1,0),(center_x+dx,85.4,center_z+dz),2.15)
obstacles.remove(well);printables.pop('hd44-well');union(back,well)
# Printed carrier uprights sit to the sides of the native panel mounting holes. Service wiring faces rear.
def carrier(u,v,w):return [89-u,55+w,148-v]
def daughter(u,v,w):return [34-u,61.9+w,133.3-v]
def card(i,u,v,w):return [76-20*(i-1)+w,-44+u,105-v]
def transform(poly,fun):
 return [fun(*p) for p in poly]
def prism3(name,poly,lo,hi,transformer,cl,ma):
 vert=transform([(x,y,z) for z in [lo,hi] for x,y in poly],transformer)
 n=len(poly);faces=[tuple(reversed(range(n))),tuple(range(n,2*n))]+[(i,(i+1)%n,n+(i+1)%n,n+i) for i in range(n)]
 o=m.mesh(name,vert,faces);melt=o.data;melt.flip_normals() if np.linalg.det(np.array([np.subtract(transformer(*q),transformer(0,0,0)) for q in [(1,0,0),(0,1,0),(0,0,1)]]))<0 else None
 return setobj(o,cl,ma)
def capsule(name,lo,hi,tr,c,ma):
 return prism3(name,[(lo[0],lo[1]),(hi[0],lo[1]),(hi[0],hi[1]),(lo[0],hi[1])],lo[2],hi[2],tr,c,ma)
def height(board,r,ft):
 if r.startswith('TP'):return .10
 if board=='hub-controller':
  if r=='U1':return 15.
  if r=='K1':return 19.4
  if r in ['U15','U16','U22']:return 10.5
  if r=='U21':return 11.7
  if r=='R90':return 11.
  if r=='J20':return 3.30
  if r.startswith('J'):
   if r in ('J21','J22','J23'):return 14.
   if r=='J24':return 10.1
   return 6.
 if board=='axis-power':
  if r=='U1':return 11.7
  if r.startswith('K'):return 8.5
  if r.startswith('J'):return 4.8
  if 'Electrolytic' in ft or 'Radial' in ft or 'Panasonic_D' in ft:return 8.2
 if r[0] in 'UQ':return 2.7
 if '1210' in ft:return 2.75
 if 'Electrolytic' in ft or 'Radial' in ft:return 11.
 return 1.7 if 'D_SMA' in ft else .95
packages={};blocks={}
def populate(name,slug,tr):
 native=data[name];obj=obstacle(prism3(slug+' | routed board',native['outline'],-1.6,0,tr,boards,pcb),'pcb')
 for ref,d in native['parts'].items():
  if ref.startswith('H'):
   for pin,u,v,drill in d['pads']:hole(obj,tr(u,v,-2.),tr(u,v,.5),drill/2)
 for r,d in native['parts'].items():
  if r.startswith('H') or (name=='hub-interface'):continue
  (u,v),(U,V)=d['bbox'];h=height(name,r,d['foot'])
  if name=='hub-controller' and r in ('J21','J22','J23'):
   # Rotate the symmetric two-pin block 180 degrees about its two pad centers.
   # Carrier-pad numbering stays authoritative. This moves the insertion side away from R90.
   uc,vc=d['xy'];v,V=2*vc-V,2*vc-v
   # Keep the complete mated courtyard as a conservative wiring exclusion.
   corners=np.array([tr(xx,yy,z) for xx in (u,U) for yy in (v,V) for z in (0,h)])
   route_box=[corners.min(0).tolist(),corners.max(0).tolist()]
   u,U=uc-2.54,uc+7.62;v,V=vc-4.60,vc+5.20;h=13.80
  ma=ivory if r.startswith('J') else (steel if r=='RS1' else black if r[0] in 'UQKD' else darksteel)
  pack=capsule(slug+' '+r+' | '+d['part'],(u,v,0),(U,V,h),tr,boards,ma)
  if name=='hub-controller' and r in ('J21','J22','J23'):pack['wire_exclusion']=json.dumps(route_box)
  packages[(slug,r)]=obstacle(pack,'component')
  if r.startswith('J'):
   mid=[(u+U)/2,(v+V)/2,h]
   if name=='axis-power': endpoint=tr(-.7 if r=='J1' else 76.7,mid[1],2.45)
   else:endpoint=tr(mid[0],mid[1],h)
   ends[slug+'.'+r]=endpoint
  elif (name=='axis-power' and r=='U1') or (name=='hub-controller' and r in ('U21','K1')):
   pt=tr((u+U)/2,(v+V)/2,h+.02)
   label=text('TRACO  6 W' if r.startswith('U') else 'OMRON',pt,1.25,white,'top')
   if name=='axis-power':label.rotation_euler=(math.pi/2,0,math.pi/2)
   else:label.rotation_euler=(math.pi/2,0,math.pi)
 blocks[slug]=obj
 return obj
cc=populate('hub-controller','CARRIER',carrier)
pb=populate('hub-interface','HD44',daughter)
for i in range(1,9):populate('axis-power',f'AX{i:02}',lambda u,v,w,i=i:card(i,u,v,w))
for i in range(1,9):
 label=text('AX %02d'%i,(76-20*(i-1)+.03,-43.5,103.7),1.45,white,'top')
 label.rotation_euler=(math.pi/2,0,math.pi/2)
# Actual daughter male header and rear-facing flange rather than a second cable or breakout.
hd=obstacle(rr('J1 | NorComp HD44 flange',2,123,53.05,12.50,2.4,67.2,68.0,boards,steel),'hd44')
cut(hd,recess('HD shell passage',2,123,dprofile(41.1,9.5,2.1),66.,69.,case,black))
for xx in [-23.52,23.52]:
 hole(hd,(xx+2,66.5,123),(xx+2,69,123),1.58)
 cyl('HD44 | female screwlock',(xx+2,68.3,123),(xx+2,73.1,123),2.65,boards,steel,6)
sh=obstacle(recess('HD44 | keyed mating shell',2,123,dprofile(41.1,9.55,2.12),66.9,76.20,boards,steel),'hd44')
cut(sh,recess('hood bore',2,123,dprofile(40.45,8.85,1.85),66.65,76.4,case,black))
bed=recess('HD44 | contact dielectric',2,123,dprofile(39.7,8.10,1.75),61.92,70.7,boards,black)
for q,u,v,dr in data['hub-interface']['parts']['J1']['pads']:
 if q:
  x,y,z=daughter(u,v,0);cyl('HD44 | contact '+q,(x,70.68,z),(x,75.12,z),.28,boards,copper,14)
mate=obstacle(capsule('HD44 | TMM male header body',(10.,17.83,-3.60),(54.,21.77,-1.60),daughter,boards,black),'hd44')
for ref in ('H1','H2'):
 u,v=data['hub-interface']['parts'][ref]['xy'];x,_,z=daughter(u,v,0)
 cyl(ref+' | mating guide spacer',(x,55.,z),(x,60.3,z),2.3,boards,ivory)
 cyl(ref+' | M2.5 guide fastener',(x,52.4,z),(x,63.25,z),1.20,boards,darksteel)
# Convertible carrier feet support four real Ø2.7 fixing holes with M2.5 screws.
for u in (3.5,174.5):
 x,_,_=carrier(u,0,0)
 upright=box('Carrier | mounting rail',x-3.9,x+3.9,46.5,50.3,7.8,147.8,rack,graphite)
 foot=box('rail foot',x-3.65,x+3.65,39.7,52.5,8.,11.0,rack,graphite);union(upright,foot)
 for yy in (42.,):hole(upright,(x,yy,7.5),(x,yy,12.),1.67);hole(base,(x,yy,3.),(x,yy,9.),1.60)
 for v in (3.5,124.5):
  _,_,z=carrier(u,v,0)
  union(upright,cyl('carrier screw boss',(x,49.8,z),(x,53.4,z),3.1,rack,graphite))
  hole(upright,(x,46.0,z),(x,54,z),1.06)
  cyl('Carrier | M2.5 screw',(x,50.7,z),(x,55.65,z),1.23,rack,darksteel);screw('Carrier | head',(0,1,0),(x,55.,z),2.15)
 printed('carrier-rail-'+str(round(x)),upright)
# One removable rack holds all four holes of all eight tiles on sleeved M2.5 rods.
for x in (-71.7,93.):
 frame=box('Rack | endplate',x-1.85,x+1.85,-43.2,30.3,57.0,106.8,rack,graphite)
 cut(frame,box('endplate service window',x-2.2,x+2.2,-32.,20.,73.,98.,case,black))
 for u,v in [(3,3),(73,3),(3,33),(73,33)]:
  yy,zz=-44+u,105-v;hole(frame,(x-2.4,yy,zz),(x+2.4,yy,zz),1.40)
 for yy in (-31.,17.):
  lug=box('rack foot',x-4,x+4,yy-3.7,yy+3.7,56.5,60.1,case,graphite);union(frame,lug)
  hole(frame,(x,yy,56.),(x,yy,62.),1.60)
 printed('card-rack-end-'+str(round(x)),frame)
for u,v in [(3,3),(73,3),(3,33),(73,33)]:
 yy,zz=-44+u,105-v
 cyl('M2.5 rod | tile datum',( -76.,yy,zz),(97.1,yy,zz),1.24,rack,steel)
 for i in range(7):
  x=76-i*20;cyl('18.4 mm insulating spacer',(x-20,yy,zz),(x-1.6,yy,zz),2.20,rack,ivory)
 for lo,hi in [(-69.85,-65.6),(76.,91.15)]:cyl('Rack | end sleeve',(lo,yy,zz),(hi,yy,zz),2.2,rack,ivory)
 for cx in (-74.7,95.8):cyl('M2.5 hex nut',(cx-1.,yy,zz),(cx+1.,yy,zz),2.86,rack,darksteel,6)
for yy in (-31.,17.):
 beam=printed('rack-crossbar-'+str(round(yy)),box('Rack | transverse crossbar',-98.,99.,yy-3.4,yy+3.4,53.0,56.50,rack,graphite))
 for xx in (-71.7,93.,-95.,97.):hole(beam,(xx,yy,52.6),(xx,yy,57.1),1.60)
 for xx in (-71.7,93.):
  cyl('Rack | M3 captive nut',(xx,yy,50.8),(xx,yy,53.0),3.0,rack,darksteel,6)
  screw('Rack | M3 endframe',(0,0,1),(xx,yy,60.2),2.7)
 for xx in (-95.,97.):screw('Rack | M3 crossbar',(0,0,1),(xx,yy,56.51),2.4)
 for xx in (-95.,97.):
  obstacle(cyl('Rack | isolated aluminium riser',(xx,yy,8.),(xx,yy,53.),3.3,rack,darksteel),'post')
  hole(base,(xx,yy,3.),(xx,yy,9.),1.65)
# SD-50A-12 bounding case uses 39 mm rather than the catalog headline 37 mm.
psx,psy=-1.,-1.;xmin,xmax=psx-79.5,psx+79.5;ymin,ymax=psy-48.5,psy+48.5
supply=obstacle(box('SD-50A-12 | tolerance case',xmin,xmax,ymin,ymax,11.,50.,power,steel),'supply')
# Shallow top slots visualize the real shroud, while the full volume remains a wiring exclusion.
for i in range(15):
 x=xmin+32+i*7.7
 for sy in [-26.,7.]:
  cut(supply,zsolid('vent',x,sy,3.0,23.,1.45,49.15,50.4,power,black))
  box('Converter | dark vent',x-1.35,x+1.35,sy-10.55,sy+10.55,49.14,49.18,power,black)
for dx in (24.,102.):
 x=xmin+dx;y=ymax-65.
 cyl('Converter | M3 mounting spacer',(x,y,8.),(x,y,11.),3.4,power,ivory);hole(base,(x,y,3.),(x,y,9.),1.67)
 cyl('Converter | M3 bottom screw',(x,y,5.15),(x,y,14.),1.42,power,darksteel)
for i in range(5):
 x=xmin+6.;y=ymax-16-i*9.5
 block=box('Converter | terminal '+str(i+1),xmin-.9,x+6,y-3.5,y+3.5,40,50.2,power,black)
 cyl('Converter | clamping screw',(x,y,50.15),(x,y,50.8),2.2,power,steel);ends['PS.'+str(i+1)]=[xmin-1.0,y,46.]
text('SD-50A-12',(22,39,50.06),4.2,ink,'top')
# Cable terminations use named socket centers with a defined mating direction.
ends.update({'CONTROL.ARM':[10,-28.6,132.],'CONTROL.STOP':[62,-28.6,132.],'DC':[dcx,67.9,dcz],'EXT':[ex,66.4,ez],'USB':[ux,83.55,uz]})
for o in [cover,front,back,base,plate]:bevel(o,.49)

# A bonded metal tab continues from the connector flange behind the printed insert.
tab=obstacle(box('FG | metal flange bonding tab',-41.5,-20.3,66.2,66.9,121.5,124.5,boards,steel),'bond')
hole(tab,(-21.52,66.0,123),(-21.52,67.2,123),1.57)
ends['HD44.BOND']=[-41.52,66.55,123.]
# Moulded PH plugs are retained and all 32 mating faces are represented.
for i in range(1,9):
 for t in (1,2):
  a=f'AX{i:02}.J{t}';n=i if t==1 else i+10;b='CARRIER.J'+str(n);half=7.3 if t==1 else 5.3
  x,y,z=ends[a];sgn=-1 if t==1 else 1
  obstacle(box(a+' | fitted PH plug',x-2.,x+2.,min(y,y+sgn*5.8),max(y,y+sgn*5.8),z-half,z+half,wires,ivory),'plug')
  x,y,z=ends[b];obstacle(box(b+' | fitted PH plug',x-half,x+half,y,y+5.2,z-2.,z+2.,wires,ivory),'plug')
# Distinguish the three horizontal terminal mouths from the screw-access faces.
for ref in ['J21','J22','J23']:
 x,y,z=ends['CARRIER.'+ref];_,v=data['hub-controller']['parts'][ref]['xy']
 for pin,u,_,_ in data['hub-controller']['parts'][ref]['pads']:
  ends['CARRIER.'+ref+'.'+pin]=[89-u,60.5,148-v+5.15]
# Side-exit micro-B plug envelope with 12.0 mm axial depth and 4.5 mm thickness.
micro=obstacle(box('Pico | 90 degree Micro-B plug envelope',49.,70.5,61.75,66.25,12.5,24.00,boards,black),'usb')
ends["PICO.USB"]=[49.,64.,16.8]
bpy.context.view_layer.update()
route_info={'ends':ends,'obstacles':[{ 'name':o.name,'class':o['obstacle_class'],'box':json.loads(o['wire_exclusion']) if 'wire_exclusion' in o else bounds(o)} for o in obstacles if o['obstacle_class']!='enclosure']}
for o in list(rack.objects):
 if o.name.startswith(('Rack | transverse','Carrier | mounting rail','Rack | endplate','18.4 mm insulating','M2.5 rod','Rack | end sleeve')):
  route_info['obstacles'].append({'name':o.name,'class':'rack','box':bounds(o)})
route_info['obstacles'] += [{'name':'HD44 well conservative','class':'panel','box':[[-38.5,64.45,106.5],[42.5,87.3,136.0]]}]
(out/'route-input.json').write_text(json.dumps(route_info,indent=1))
print('ROUTING DATA EXPORTED',flush=True)
if args.geometry_only:
 bpy.ops.wm.save_as_mainfile(filepath=str(out/'geometry.blend'),compress=True)
