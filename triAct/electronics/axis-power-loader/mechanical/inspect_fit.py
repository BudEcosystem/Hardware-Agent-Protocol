"""Reopen the dual-feed tray; interrogate insulation, splice, endpoints, leads and service geometry."""
import bpy, json, hashlib, itertools
from pathlib import Path
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
HERE=Path(__file__).resolve().parent;BASE=HERE.parent
scene=bpy.context.scene;dg=bpy.context.evaluated_depsgraph_get()
root=bpy.data.collections['Loader tray • bench assembly'];new=bpy.data.collections['AX09 • separately supplied pod']
def model(obj):
    ob=obj.evaluated_get(dg);me=ob.to_mesh();me.calc_loop_triangles()
    pts=[ob.matrix_world@v.co for v in me.vertices];fs=[list(t.vertices) for t in me.loop_triangles]
    ob.to_mesh_clear();a=np.array(pts);return dict(o=obj,n=obj.name,k=obj.get('kind','existing'),lo=a.min(0),hi=a.max(0),v=pts,f=fs,t=BVHTree.FromPolygons(pts,fs,all_triangles=True))
rows=[model(o) for o in root.all_objects if o.type in ('MESH','CURVE')];areas={r['n']:r for r in rows}
def contact(a,b):
    if (np.minimum(a['hi'],b['hi'])-np.maximum(a['lo'],b['lo'])<.015).any():return False
    if a['t'].overlap(b['t']):
        # A seating plane can overlap triangles while the hard solids do not intersect.
        # Offset the small AX09 part 3 microns toward its centre on each Cartesian axis.
        o=next((v for v in (b,a) if v.get('k') in ('splice','post')),None)
        if o is None:return True
        other=a if o is b else b
        if other['n']!='Service deck':return True
        ctr=(o['lo']+o['hi'])/2
        inner=[Vector(np.asarray(p)+.003*np.sign(ctr-np.asarray(p))) for p in o['v']]
        return bool(other['t'].overlap(BVHTree.FromPolygons(inner,o['f'],all_triangles=True)))
    # Catch a small insulated lead/envelope completely inside another part.
    for p,q in [(a,b),(b,a)]:
        for pt in p['v'][:6]:
            hit,normal,_,d=q['t'].find_nearest(pt)
            if d>.02 and (pt-hit).dot(normal)<-.02:return True
    return False
problems=[];matings=[];precheck=0
def intended(a,b):
    for a,b in ((a,b),(b,a)):
        ak,bk=a['k'],b['k'];an,bn=a['n'],b['n']
        if ak=='wire':
            net=an.split(' | ')[1].split()[0]
            if bk=='splice' and bn.startswith('AX09 | '+net+' 221'):return 'stripped terminal inside corresponding splice face'
            if 'to J3' in an and bk=='plug':return 'branch end in keyed PHR-2'
            if 'J1 continuation' in an and bn=='Field 1 EXT panel pigtail':return 'continuation inside original VH harness jacket at its free end'
        if ak=='tie' and bk=='tie' and an.split(' retaining')[0]==bn.split(' retaining')[0]:return 'joined corners of same closed strap'
        if ak=='lever' and bk=='splice' and an.split(' lever')[0]==bn.split(' 221')[0]:return 'actuator seated in its purchased housing'
    return None
for a,b in itertools.combinations(rows,2):
    if a['o'] not in new.objects[:] and b['o'] not in new.objects[:]:continue
    if (np.minimum(a['hi'],b['hi'])-np.maximum(a['lo'],b['lo'])<.015).any():continue
    precheck+=1
    if not contact(a,b):continue
    reason=intended(a,b)
    (matings if reason else problems).append([a['n'],b['n']]+([reason] if reason else []))
# Pull the supplemental housing with its strain-relieved pair in hand. Rigid obstacles only; the two leads belonging to it move with the plug.
p=areas['AX09 | PHR-2 two-wire plug'];lo=p['lo'];hi=p['hi']+np.array([0,0,6.])
service=[]
corners=[Vector((x,y,z)) for z in (lo[2],hi[2]) for y in (lo[1],hi[1]) for x in (lo[0],hi[0])]
faces=[(0,2,3,1),(4,5,7,6),(0,1,5,4),(2,6,7,3),(0,4,6,2),(1,3,7,5)]
sweep=dict(lo=lo,hi=hi,v=corners,t=BVHTree.FromPolygons(corners,faces))
for a in rows:
    if a is p or a['k']=='wire' and 'to J3' in a['n']:continue
    sep=np.maximum(np.maximum(lo-a['hi'],a['lo']-hi),0)
    if np.linalg.norm(sep)<.01 and contact(sweep,a):service.append(a['n'])
assert not service,service
# Nominal underside margin to the deck flat, with 2 mm maximum solder tails. Compare board-side and through-device registration directly.
tails=[r for r in rows if r['k']=='tail'];card=[r for r in rows if r['k']=='board part'];assert len(tails)>25
underside=min(r['lo'][2] for r in tails+card);assert underside>=39.5
j3=areas['AX09 | J3 HK pair'];assert abs(j3['hi'][2]-50.2)<.001
for n,(ox,oy) in {'HK12':(-291.3,132.4),'HRET':(-289.3,132.4)}.items():
    o=areas['AX09 | '+n+' to J3']['o'];last=o.data.splines[0].points[-1].co
    assert abs(last.x-ox)<.001 and abs(last.y-oy)<.001 and 52.6<last.z<52.9
src=BASE.parents[1]/'design/loader-tray/review/Loader-tray.blend'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
res={'native_sha256':sha(Path(bpy.data.filepath)),'board_sha256':scene['ax09_pcb_sha256'],'source_tray_sha256':sha(src),
    'candidate_pairs':precheck,'unexpected_contacts':problems,'modeled_interfaces':matings,'plug_6mm_axial_withdrawal_obstructions':service,'modeled_through_leads':len(tails),
    'lowest_component_or_trimmed_lead_above_flat_deck_mm':round(underside-36,3),'J3_pin1_global_mm':[-291.3,132.4,44.],
    'scope':'Rigid secured tray and local cable surfaces. Through pins include 2 mm solder-tail allocation; actual fillets, receiver bores, wire strip lengths, bend springback, crimp retention, hand/tool access and external cut-to-length EXT loom need measurement.'}
assert res['board_sha256']==sha(BASE/'axis-power-loader.kicad_pcb') and res['source_tray_sha256']==scene['original_tray_sha256']
(BASE/'review'/'tray-fit.json').write_text(json.dumps(res,indent=2)+'\n')
print('FIT',json.dumps(problems,indent=2),flush=True)
if problems:raise ValueError('Unintended contact')
