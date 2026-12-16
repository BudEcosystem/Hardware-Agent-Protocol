"""Install the positive selector on the no. 04 transfer-dock reference frame."""
from pathlib import Path
import hashlib,json,math,sys
import bpy,numpy as np
from mathutils import Matrix,Vector
P=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(P/'gate'),str(P.parent/'transfer-dock')]
from geometry import SERVO
from fitting import mill
BASE=P.parent/'first-pickup/review/First-pickup.blend'
BASE_SHA='bbfdfed265d80a6612a1e4bcc71621050795eb6ae273f7d11c5a0295207d3417'
HOLD='Positive gate and trapped carriage key'
SNAME='Cabled Gemko field workstation'

def link(o,p):
 o.parent=p; o.matrix_parent_inverse=p.matrix_world.inverted()
def driver(o,path,idx,expression,vars):
 c=o.driver_add(path,idx) if idx is not None else o.driver_add(path)
 d=c.driver
 for name,(target,prop) in vars.items():
  v=d.variables.new();v.name=name;v.targets[0].id=target;v.targets[0].data_path=prop
 d.expression=expression
def spring_mesh(shift):
 pts=[];N=96;M=10
 start=-82.60+shift;end=-75.96
 for i in range(N+1):
  f=i/N;a=f*2*math.pi*6
  for j in range(M):
   b=math.tau*j/M;rr=1.29+.11*math.cos(b)
   pts.append((-120+rr*math.cos(a),start+(end-start)*f+.11*math.sin(b),176.9+rr*math.sin(a)))
 faces=[]
 for i in range(N):
  for j in range(M):
   n=(j+1)%M;faces.append((i*M+j,i*M+n,(i+1)*M+n,(i+1)*M+j))
 faces.extend([tuple(range(M-1,-1,-1)),tuple(range(N*M,(N+1)*M))])
 return pts,faces
def apply():
 s=bpy.data.scenes[SNAME];bpy.context.window.scene=s;s.frame_set(130)
 assert HOLD not in bpy.data.collections
 coll=bpy.data.collections.new(HOLD);s.collection.children.link(coll)
 lift=bpy.data.objects['Magazine Z indexing carriage'];head=bpy.data.objects['Slide transfer Y'];gate=bpy.data.objects['Cassette • retaining comb']
 rotor=bpy.data.objects['Pickup | gate swivel shaft axis']
 for o in list(bpy.data.objects):
  if o.name=='Cassette | printable comb' or o.name.startswith(('Pickup | FP02 flush M2 cheek screw','Pickup | FP02 equal-arm rocker','Pickup | FP02 fixed bearing and cam frame','Pickup | FP02 swivel shaft, six stops','Comb actuator •','Comb • return spring','Comb • guide pin','Comb • plunger','Comb spring •','Comb • pushrod')):
   bpy.data.objects.remove(o,do_unlink=True)
 def empty(name,origin,p):
  o=bpy.data.objects.new('Gate handoff | '+name,None);coll.objects.link(o);o.location=origin;o.empty_display_size=2.;link(o,p);bpy.context.view_layer.update();return o
 yoke=empty('direct double-thrust lift',(0,0,0),lift)
 bolt=empty('two-ended lock and indexed cam followers',(0,0,0),lift)
 horn=empty('HS-5055MG shaft axis',(SERVO[0]+5.29,SERVO[1]+23.9,SERVO[2]),lift)
 roots={'head':head,'fixed':lift,'yoke':yoke,'bolt':bolt,'horn':horn,'rotor':rotor,'base':None,'jaw':bpy.data.objects['Slide jaw far']}
 raw=np.load(P/'cad/gate-mesh.npz');meta=json.loads((P/'cad/gate-index.json').read_text())
 matmap={'stainless':'steel','steel':'steel','bronze':'copper','aluminium':'frame','servo':'dark','dark':'dark','board':'frame','bright':'steel'}
 colors={'stainless':(.36,.43,.44),'steel':(.44,.49,.50),'bronze':(.62,.35,.12),'aluminium':(.18,.27,.27),'servo':(.086,.11,.13),'dark':(.036,.046,.046),'board':(.060,.27,.20),'bright':(.82,.84,.78)}
 materials={}
 for label,color in colors.items():
  m=bpy.data.materials.new('Gate kit | '+label);m.diffuse_color=(*color,1);m.use_nodes=True
  n=m.node_tree.nodes.get('Principled BSDF');n.inputs['Base Color'].default_value=(*color,1)
  n.inputs['Roughness'].default_value=.38;n.inputs['Metallic'].default_value=.62 if label in ('bronze','steel','stainless','aluminium') else .08;materials[label]=m
 def mesh(code,name,v,f,group,material):
  m=bpy.data.meshes.new(code+' | '+name);m.from_pydata(v,[],f);m.update()
  o=bpy.data.objects.new('Gate | '+code+' '+name,m);coll.objects.link(o)
  mat=materials['dark' if code=='G15' else material]
  m.materials.append(mat);o['gate_part']=code;o['gate_group']=group
  if roots[group]:link(o,roots[group])
  if group=='rotor':o.matrix_parent_inverse=Matrix.Translation((133,121,0))
  return o
 for k,r in meta.items():
  shape='R0' if k=='G15' else k
  mesh(k,'Integral six-tooth shutter and dark target boss' if k=='G15' else r['label'],raw[shape+'v'].tolist(),raw[shape+'f'].tolist(),r['group'],r['material'])
 # Input is the existing editable 3.75-mm phase control. Set the actuator angle
 # from the actual M1 horn pin radius rather than a linear control interpolation.
 h={'h':(gate,'location[2]')};xvars={'x':(bpy.data.objects['Slide transfer X'],'location[0]'),'y':(head,'location[1]')}
 driver(yoke,'location',2,'-h',h)
 driver(bolt,'location',1,'3.8*min(1,max(0,(3.75-abs(x+80))/3.45)) if abs(y+112)<0.01 else 0',xvars)
 driver(horn,'rotation_euler',1,'asin((1.875-h)/6.72887)-0.16270',h)
 # True changing end spacing on the non-powered lock spring, including both
 # wire section and its guide rod. Height is bounded by the two metal seats.
 v,f=spring_mesh(0);o=mesh('G14','compression spring',v,f,'fixed','steel');o.shape_key_add(name='Locked seated length')
 kk=o.shape_key_add(name='Bolt fully withdrawn')
 for vert,xyz in zip(kk.data,spring_mesh(3.8)[0]):vert.co=xyz
 driver(kk,'value',None,'v/3.8',{'v':(bolt,'location[1]')})
 for xx in (-142.9,-133.1):mill(bpy.data.objects['X drive • common structural bed'],axis=((xx,-91.65,120.10),(xx,-87.18,120.10),.95))
 # Deposit/closing can be accepted only while the supported glass stays
 # ahead of the seated shutter throughout the trapped well's play. Finish
 # the existing hard heel stop 0.030 mm longer, leaving 0.480 travel.
 stop=bpy.data.objects['Pickup | FP03 0.51 mm hard heel limit']
 for v in stop.data.vertices:
  if v.co.x>-40.66:v.co.x+=.030
 stop.data.update();stop['finished_heel_limit_mm']=.480
 # Tap two known solid areas on the far side of the actual translating cantilever.
 for x in (-202.5,-192.25):mill(bpy.data.objects['Gripper • cantilever'],axis=((x,-142.25,160.55),(x,-137.27,160.55),.94))
 s.frame_set(350);return coll
def build():
 assert hashlib.sha256(BASE.read_bytes()).hexdigest()==BASE_SHA
 bpy.ops.wm.open_mainfile(filepath=str(BASE));apply()
 bpy.context.preferences.filepaths.save_version=0
 bpy.ops.wm.save_as_mainfile(filepath='/tmp/tri-passive/Gate.blend',compress=True)
if __name__=='__main__':build()
