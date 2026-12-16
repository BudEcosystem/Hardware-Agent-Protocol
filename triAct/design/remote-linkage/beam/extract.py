"""Extract evaluated mounted meshes and independent endpoint witnesses from the reopened native."""
from pathlib import Path
import hashlib,json,sys
import bpy,numpy as np
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P));import patch
sys.path.insert(0,str(P.parents[1]/'service-fit/workstation'));import check as w
D=Path(sys.argv[sys.argv.index('--')+1]);D.mkdir(exist_ok=True,parents=True)
C=bpy.data.collections[patch.COL];own={o.name:o for o in C.objects}
root=bpy.data.objects['Optical path selector'];M=np.array(root.matrix_world);ref=np.array([x for x in (M@np.array([-15.5,0,0,1]))][:3])
(D/'curve.json').write_text(json.dumps(dict(before=list(C['cubic_source_world_mm']),after=list(C['cubic_fitted_world_mm'])))+'\n')
def key(v):return (v.instance_root or '')+'::'+v.name
patch.pose(-1);p,_=w.gather();named={key(v):v for v in p}
mine=[v for v in named.values() if v.name in own or v.name in ('Selector grip','Phototube beam selector')]
R=[]
for v in named.values():
    if not any(np.all(a.low<v.high+9) and np.all(v.low<a.high+9) for a in mine):continue
    o=own.get(v.name);grp=o.get('beam_motion','fixed') if o else 'fixed'
    user=bool(o) or v.name in ('Selector grip','Phototube beam selector')
    if v.name in ('Selector grip','Phototube beam selector'):grp='slide'
    if v.instance_root=='Optical path selector':
        if v.name.startswith(('small •','Sensor • code strip','Handwheel •')) or v.name in patch.pod_motion.OUT:grp='rotor'
        elif v.name in patch.pod_motion.MOTOR:grp='motor'
    if v.name==patch.PRE+'Continuous NiTi core':grp='wire'
    R.append(dict(id=key(v),name=v.name,group=grp,kit=user,source=v))
geo={};material=[]
contacts=[]
for i,a in enumerate(R):
    for b in R[i+1:]:
        if not (a['kit'] or b['kit']):continue
        p,q=a['source'],b['source']
        if np.all(p.low<=q.high+.0001) and np.all(q.low<=p.high+.0001) and w.solid_hit(p,q):contacts.append([a['id'],b['id']])
for i,r in enumerate(R):
    v=r.pop('source');r['i']=i
    xyz=v.xyz.copy().astype('f8')
    if r['group']=='wire':
        # Both longest free endings simultaneously form a superset of the working core at all positions.
        xyz[-32:,2]+=patch.g.selector_travel_mm(18.)
    geo[str(i)+'v']=xyz;geo[str(i)+'f']=np.array(v.faces,dtype='i4')
    material.append((r['id'],v.xyz.min(0),v.xyz.max(0)))
np.savez_compressed(D/'native.npz',**geo)
# Validate reconstructed motion using three source-mesh vertices at actual reopened end/middle poses.
sample={}
for q in (-1.,-.5,0.,.5,1.):
    patch.pose(q);arr,_=w.gather();values={key(v):v for v in arr}
    out={}
    for r in R:
        if r['group'] not in ('fixed','wire'):
            v=values[r['id']].xyz;out[r['id']]=v[[0,len(v)//3,-1]].tolist()
    sample[str(q)]=out
scope=dict(parts=R,initial_mesh_or_containment_contacts=contacts,manual_selector_axis=np.array(bpy.data.objects['Nosepiece index'].matrix_world)[:3,2].tolist(),motor_pivot_world=ref.tolist(),
           native_sha256=hashlib.file_digest(open(bpy.data.filepath,'rb'),'sha256').hexdigest(),oracle=sample)
(D/'extract.json').write_text(json.dumps(scope)+'\n')
print('Extracted',len(R),'evaluated members')
