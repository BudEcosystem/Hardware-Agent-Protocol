"""FCL triangulated distance and continuous interval bounds for the physical motion. Input from Blender extract.py."""
from pathlib import Path
from itertools import combinations
import json,math,sys,numpy as np,fcl
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P.parents[1]));import beam_geometry as g
D=Path(sys.argv[1]);dest=Path(sys.argv[2]);m=json.loads((D/'extract.json').read_text());R=m['parts'];V=np.load(D/'native.npz');E=np.eye(3)
pivot=np.array([53.,0.,224.]);mp=np.asarray(m['motor_pivot_world']);W=np.array([0.,g.LOWER_Y,g.LOWER_Z]);Z=np.array([0.,0.,1.]);X=np.array([1.,0.,0.])
def params(gr,ang):
    t=g.selector_travel_mm(ang)
    if gr in ('rotor','motor'):
        a=math.radians(ang+18)*(1 if gr=='rotor' else -45/17);c=math.cos(a);s=math.sin(a)
        R=np.array([[c,0,s],[0,1,0],[-s,0,c]]);p=pivot if gr=='rotor' else mp
        return R,p-R@p
    if gr=='upper':return E,t*Z
    if gr=='lower':return E,-t*W
    if gr=='slide':return E,t*X
    return E,np.zeros(3)
for r in R:
    i=r['i'];v=V[str(i)+'v'];f=V[str(i)+'f'];geom=fcl.BVHModel();geom.beginModel(len(v),len(f));geom.addSubModel(v,f);geom.endModel()
    r['obj']=fcl.CollisionObject(geom);r['pts']=v[[0,len(v)//3,-1]];r['xyz']=v;r['lo']=v.min(0);r['hi']=v.max(0);r['near']=set()
    gr=r['group'];rad=np.linalg.norm((v-(pivot if gr=='rotor' else mp))[:,[0,2]],axis=1).max() if gr in ('rotor','motor') else 0.
    r['speed']=rad*(45/17 if gr=='motor' else 1) if rad else g.CRANK_RADIUS_MM*math.cos(math.radians(20))/g.LOWER_Z if gr in ('slide','lower','upper') else 0.
max_oracle=0
for q,d in m['oracle'].items():
    for r in R:
        if r['id'] in d:
            rot,tr=params(r['group'],float(q)*18)
            error=np.abs(r['pts']@rot.T+tr-np.array(d[r['id']])).max();max_oracle=max(max_oracle,float(error))
            assert error<.0003,(q,r['id'],error)
def nick(x):return x['name'].removeprefix('AX08 | ')
def classification(a,b):
    """Return the specific intended interface; family checks apply only to related port/brace positions."""
    a,b=sorted([nick(a),nick(b)]);s={a,b};words=' '.join([a,b])
    if ('Fixed formed conduit' in s or 'Continuous NiTi core' in s) and ('PTFE sliding liner' in s):return 'coaxial jacket / liner / running core'
    if 'Continuous NiTi core' in s and any(x.startswith(k) for x in s for k in ('B05 ','B08 ')):return 'swaged NiTi terminal'
    if 'Fixed formed conduit' in s and (any(x.startswith(('B01 ','B12 ')) for x in s) or 'Rear gland M2 keeper' in s):return 'retained housing termination'
    if 'Rear gland M2 keeper' in s and any(x.startswith('B01 ') for x in s):return 'M2 gland retention thread'
    if any(x.startswith(('B01 ','B13 ')) for x in s) and any(x.startswith('Bar M3') for x in s):return 'bracket mounting screw'
    if any(x.startswith('B01 ') for x in s) and (any(x.startswith('B13 ') for x in s) or 'GFM-0608-06 installed bush' in s):return 'bracket mounting face / bearing press fit'
    if any(x.startswith('Overtravel M2') for x in s) and any(x.startswith('B01 ') for x in s):return 'M2 travel-stop adjustment thread'
    if any(x.startswith('B02 ') for x in s) and ('Axial M2 low head' in s or any(x.startswith('B03 ') for x in s)):return 'shaft-to-crank key and retaining thread'
    if any(x.startswith('B03 ') for x in s) and ('Axial M2 low head' in s or any(x.startswith('B04 ') for x in s)):return 'crank shoulder-pin thread / keeper seat'
    if any(x.startswith('B02 ') for x in s) and 'small • ribbed cuff' in s:return 'elastomer drive cuff on 16 mm shaft drum'
    if any(x.startswith('Stand pad') for x in s) and (any(x.startswith(('B13 ','B14 ')) for x in s) or 'Arm • baked enamel' in s):return 'clamp pad to jaw/actual cast arm'
    if any(x.startswith(('B13 ','B14 ')) for x in s) and any(x.startswith('Stand washer') for x in s):return 'washer seated on clamp jaw'
    if any(x.startswith('Stand nut captive') for x in s) and any(x.startswith('B13 ') for x in s):return 'A/F nut captured against backed pocket face'
    if any(x.startswith('Stand nut') for x in s) and any(x.startswith(('Stand washer','Stand M3 tie')) for x in s):return 'M3 tie nut and washer'
    if any(x.startswith('Collar M3') for x in s) and any(x.startswith(('B06 ','B07 ')) for x in s):return 'split collar screw, engagement and seating'
    if any(x.startswith('Photo sleeve ') for x in s) and (any(x.startswith(('B06 ','B07 ')) for x in s) or 'Photo port' in s):return 'compliant protective shim against clamped photo tube'
    if any(x.startswith('B07 ') for x in s) and any(x.startswith('B12 ') for x in s):return 'M5 thread envelope'
    if any(x.startswith('B08 ') for x in s) and any(x.startswith('B09 ') for x in s):return 'distal rider shoulder-pin thread and seat'
    if any(x.startswith('Jaw M2') for x in s) and any(x.startswith(('B10 ','B11 ')) for x in s):return 'selector jaw screw seat / thread'
    if s=={'Phototube beam selector','Selector grip'}:return 'original beam-selector shaft and grip'
    return ''
req=fcl.DistanceRequest(enable_nearest_points=False);coll=fcl.CollisionRequest()
def separation(a,b):
    return fcl.distance(a['obj'],b['obj'],req,fcl.DistanceResult())
# Build sparse candidate pairs from the full stationary and moving donor geometry.
pairs=[];items=[]
for a,b in combinations(R,2):
    if not (a['kit'] or b['kit']):continue
    if not (a['kit'] and b['kit']) and not (a['name'].startswith('AX08 | ') or b['name'].startswith('AX08 | ') or a['name'] in ('Phototube beam selector','Selector grip') or b['name'] in ('Phototube beam selector','Selector grip')):continue
    speeds=0.0 if a['group']==b['group'] else (a['speed']+b['speed'])
    # Even across the full angular range these boxes cannot meet.
    pad=.64*speeds+1.0
    if np.any(a['lo']>b['hi']+pad) or np.any(b['lo']>a['hi']+pad):continue
    d=separation(a,b)
    if d>pad:continue
    mate=classification(a,b)
    row=dict(a=a['id'],b=b['id'],mate=mate,speed=speeds,minimum=d,angle=-18.,allowance=0.)
    if mate:items.append(row);continue
    pairs.append((a,b,row))
# 0.25° steps. Repeat the adaptive refinement for the small number of close interfaces.
def setangle(a,angle):
    R,T=params(a['group'],angle);a['obj'].setTransform(fcl.Transform(R,T))
def bound_pair(a,b,r):
    if r['speed']==0.:return
    speed=r['speed'];phases=144
    while True:
        best=(1e5,0.)
        for theta in np.linspace(-18.,18.,phases+1):
            setangle(a,theta);setangle(b,theta);d=separation(a,b)
            if d<best[0]:best=(d,theta)
            if d<0.:break
        r['minimum'],r['angle']=map(float,best);r['allowance']=math.radians(36/phases/2)*speed
        if best[0]-r['allowance']>.003 or best[0]<.00001 or phases>=18432:break
        phases*=2
    setangle(a,-18.);setangle(b,-18.)
for a,b,r in pairs:
    bound_pair(a,b,r)
bad=[];clear=[]
byid={r['id']:r for r in R}
for ka,kb in m.get('initial_mesh_or_containment_contacts',[]):
    if not classification(byid[ka],byid[kb]):bad.append(dict(a=ka,b=kb,lower_bound=0.,reason='initial surface/containment'))
for a,b,r in pairs:
    r['lower_bound']=r['minimum']-r['allowance']
    if r['lower_bound']<.001:bad.append(r)
    else:clear.append(r)
clear.sort(key=lambda r:r['lower_bound'])
receipt=dict(native_sha256=m['native_sha256'],distances='FCL BVH triangle distances. Continuous lower bound subtracts half the sample step times the sum of maximum rigid-member speeds. Working wire uses both longest endings simultaneously.',
             evaluated_members=len(R),source_sample_max_error_mm=max_oracle,unapproved_zero_or_negative=bad,intended_interfaces=items,nearest_unrelated=clear[:24],
             initial_mesh_or_containment_contacts=m.get('initial_mesh_or_containment_contacts',[]),
             relevant_pairs=len(items)+len(pairs))
dest.write_text(json.dumps(receipt,indent=2)+'\n')
print('AUDIT',len(R),len(pairs),len(items),'bad',[(r['a'],r['b'],round(r['lower_bound'],4)) for r in bad],flush=True)

assert not bad, 'Unapproved hard-part contact or clearance still present'
