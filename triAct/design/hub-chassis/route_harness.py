"""Route finite-diameter harness envelopes through conservative component/case exclusions."""
import argparse
import json
import math
from pathlib import Path
import numpy as np
from scipy.ndimage import distance_transform_edt
from scipy.spatial import cKDTree
from skimage.graph import MCP_Geometric

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('geometry',type=Path)
p.add_argument('output',type=Path)
args=p.parse_args()
model=json.loads(args.geometry.read_text())
e={k:np.asarray(v,float) for k,v in model['ends'].items()}
from harness_geometry import physical_obstacles
obs=physical_obstacles(model)
step=1.8
lower=np.array([-103.,-83.,9.])
upper=np.array([103.,83.,160.])
shape=tuple(np.floor((upper-lower)/step).astype(int)+1)
shape_ar=np.array(shape)
jobs=[]
def job(name,start,sd,end,ed,r,group,term1,term2,slead=6.,elead=6.):
 jobs.append(dict(name=name,start=np.array(start),end=np.array(end),sd=np.array(sd,float),ed=np.array(ed,float),radius=r,group=group,terminals=[term1,term2],slead=slead,elead=elead))
pos=(0,1,0);neg=(0,-1,0);left=(-1,0,0);down=(0,0,-1)
# Separate 2-core pigtails at power converter screw block. Keep positive/return pins distinct.
def screw_lead(name,start,sd,key,group,term):
 # MKDS enters parallel to the PCB. Leave horizontally after a 3.7 mm
 # quarter bend between the terminal block and Pico edge.
 mouth=e[key];radius=4.5
 arc=[mouth+np.array([0,radius*(1-math.cos(t)),radius*math.sin(t)]) for t in np.linspace(0,math.pi/2,16)]
 job(name,start,sd,arc[-1],pos,.94,group,term,key,7.4,4.8)
 jobs[-1]['mouth']=arc
for n,pin,ref in [(1,1,22),(2,2,22),(4,2,23),(5,1,23)]:
 q=f'PS.{n}';key=f'CARRIER.J{ref}.{pin}';screw_lead(f'PS{n}',e[q],left,key,'converter',q)
job('FG BOND',e['PS.3'],left,e['HD44.BOND'],left,.93,'converter','PS.3','HD44 shell tab')
job('USB HOST',e['PICO.USB'],left,e['USB'],neg,1.75,'USB','Pico Micro-B','Split rear gland',7.,5.)
for pin,x in [(1,2.2),(2,-2.2)]:
 screw_lead('DC '+str(pin),e['DC']+[x,0,0],np.array([(.55 if pin==1 else -.70),-.57,.46])/np.linalg.norm([(.55 if pin==1 else -.70),-.57,.46]),'CARRIER.J21.'+str(pin),'supply','DC '+('center positive' if pin==1 else 'sleeve'))
job('EXT',e['EXT'],neg,e['CARRIER.J24'],pos,2.15,'loader','EXT.1–6','J24.1–6',4.,7.)
for btn,dx in [('STOP',2.),('ARM',-2.)]:
 job(btn,e['CONTROL.'+btn],pos,e['CARRIER.J25']+[dx,0,0],pos,.95,'controls',btn+' terminals','J25.'+('1–2' if btn=='STOP' else '3–4'),6.,6.)
for i in range(1,9):
 for t,di,n,r,g in [(1,neg,i,1.6,'primary'),(2,pos,i+10,1.45,'isolated')]:
  a=f'AX{i:02d}.J{t}';b=f'CARRIER.J{n}';job(f'AX{i:02d} '+g,e[a],di,e[b],pos,r,g,a,b,6.0,5.5)
def raster(points):
 return np.clip(np.rint((np.asarray(points)-lower)/step).astype(int),0,shape_ar-1)
def samples(a,b,spacing=.4):
 return np.linspace(a,b,max(2,int(np.ceil(np.linalg.norm(b-a)/spacing))+1))
def add_box(grid,box,pad):
 a,b=np.asarray(box)
 lo=np.maximum(np.ceil((a-pad-lower)/step).astype(int),0)
 hi=np.minimum(np.floor((b+pad-lower)/step).astype(int)+1,shape_ar)
 if np.all(hi>lo):grid[tuple(slice(x,y) for x,y in zip(lo,hi))]=True
def masks(grid,pts):
 ids=raster(pts);return grid[tuple(ids.T)]
def get_occ(job):
 r=job['radius']
 occ=np.zeros(shape,dtype=bool)
 for o in obs:add_box(occ,o['box'],r+1.1)
 for j in jobs:
  if j is job:continue
  for a,d,ln in [(j['start'],j['sd'],j['slead']),(j['end'],j['ed'],j['elead'])]:
   distal=a+d*(ln+7.5); add_box(occ,[np.minimum(a,distal),np.maximum(a,distal)],j['radius']+r+.75)
 for old in done:
  coords=raster(old['samples']);temp=np.zeros(shape,bool);temp[tuple(coords.T)]=True
  occ|=distance_transform_edt(~temp)*step<r+old['radius']+1.15
 occ[[0,-1],:,:]=True;occ[:,[0,-1],:]=True;occ[:,:,[0,-1]]=True
 return occ
def simplify(path,occ):
 res=[path[0]];i=0
 while i<len(path)-1:
  j=i+1
  while j<len(path)-1 and not masks(occ,samples(path[i],path[j+1],.5)).any():j+=1
  res.append(path[j]);i=j
 return np.asarray(res)
def rounded(points):
 smooth=[points[0]]
 for k in range(1,len(points)-1):
  p=points[k];u=points[k-1]-p;v=points[k+1]-p;du=np.linalg.norm(u);dv=np.linalg.norm(v)
  if min(du,dv)<.001:continue
  length=min(4.,du*.4,dv*.4);p0=p+u*(length/du);p2=p+v*(length/dv)
  smooth.extend((1-t)**2*p0+2*t*(1-t)*p+t*t*p2 for t in np.linspace(0,1,10))
 smooth.append(points[-1]);return np.array(smooth)
def dense(points):
 return np.vstack([samples(a,b)[:-1] for a,b in zip(points,points[1:])]+[points[-1:]])
def field_route(j):
 # Both ends of every isolated cable use fixed, parallel half-loops. They
 # leave the complete central card area free and follow an identical rack path.
 start,end=j['start'],j['end'];zs=86.;roof=156.4
 yz=[(32.7,zs),(38.,zs)]
 def arc(cy,cz,r,a,b):
  for t in np.linspace(math.radians(a),math.radians(b),25)[1:]:
   yz.append((cy+r*math.cos(t),cz+r*math.sin(t)))
 arc(38.,94.,8.,-90,0)
 yz.append((46.,roof-8.));arc(54.,roof-8.,8.,180,90)
 radius=(roof-end[2])/2;yz.append((66.0,roof))
 arc(66.,roof-radius,radius,90,0);arc(66.,roof-radius,radius,0,-90)
 yz.append((end[1],end[2]))
 out=[]
 for y,z in yz:
  f=1 if y>54 else np.clip((z-94.)/(roof-8-94),0,1)
  f=f*f*(3-2*f);out.append([start[0]+f*(end[0]-start[0]),y,z])
 return np.asarray(out)
jobs.sort(key=lambda j: j['group']!='isolated')
done=[]
for j in jobs:
 if j['group']=='isolated':
  pts=field_route(j)
  done.append(dict(name=j['name'],radius=j['radius'],group=j['group'],terminals=j['terminals'],points=pts.tolist(),samples=dense(pts),length_mm=round(float(np.linalg.norm(np.diff(pts,axis=0),axis=1).sum()),2)))
  continue
 occ=get_occ(j);r=j['radius'];s=j['start']+j['sd']*(j['slead']+3.);f=j['end']+j['ed']*(j['elead']+3.)
 for label,pt in [('start',s),('end',f)]:
  idx=tuple(raster(pt))
  if occ[idx]:
   # The target can be in its own interface clearance envelope. Keep the
   # blocked cell compulsory only for the exact connector departure axis.
   occ[idx]=False
 clearance=distance_transform_edt(~occ)*step
 cost=1.+3.5/np.maximum(clearance,.1);cost[occ]=np.inf
 router=MCP_Geometric(cost,fully_connected=True)
 start=tuple(raster(s));end=tuple(raster(f))
 weights,_=router.find_costs([start],[end])
 if not np.isfinite(weights[end]):
  for pt in [s,f]:
   print('DEBUG',pt,'clearance at exit', [(o['name'],o['box']) for o in obs if (np.array(o['box'][0])-r-1.1<pt).all() and (np.array(o['box'][1])+r+1.1>pt).all()])
  raise RuntimeError((j['name'],'unreachable',s,f))
 path=lower+np.asarray(router.traceback(end))*step
 path=simplify(np.vstack([s,path,f]),occ)
 pts=rounded(np.vstack([j['start'],path,j['end']]))
 if 'mouth' in j:pts=np.vstack([pts,np.asarray(j['mouth'])[-2::-1]])
 scan=dense(pts)
 done.append(dict(name=j['name'],radius=r,group=j['group'],terminals=j['terminals'],points=pts.tolist(),samples=scan,length_mm=round(float(np.sum(np.linalg.norm(np.diff(pts,axis=0),axis=1))),2)))
 print(j['name'],done[-1]['length_mm'],flush=True)
for row in done:del row['samples']
args.output.write_text(json.dumps({'units':'mm','routes':done},indent=1)+'\n')
