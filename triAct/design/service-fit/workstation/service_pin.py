"""Exact swept cross-sections of a straight release pin and conservative swept boxes of each external tab."""
from itertools import product
from types import SimpleNamespace
import math
import numpy as np
from mathutils.bvhtree import BVHTree
from mathutils import Vector
import mount_check as fits
def blockers(parts,station,name):
    idx,world=station;R=world[:3,:3];org=world[:3,3]
    drawers=[p for p in parts if p.instance_root==idx and p.motion=='keeper']
    assert len(drawers)==6
    others=[p for p in parts if p.instance_root!=idx or not p.group]
    box_hits=[]
    def candidates(lo,hi):
        v=np.array(list(product(*zip(lo,hi))))@R.T+org
        bounds=SimpleNamespace(low=v.min(0),high=v.max(0))
        return [p for p in others if fits.in_range(p,bounds)]
    for p in drawers:
        pts=(p.xyz-org)@R;lo,hi=pts.min(0),pts.max(0)
        if p.name.endswith('keeper pull'):center=(lo[0]+hi[0])/2
        hi=hi+[13.2,0,0];middle=((lo+hi)/2)@R.T+org
        for q in candidates(lo,hi):
            v=(q.xyz-org)@R
            if fits.triangle_intersects_box(v[q.faces],lo,hi) or fits.contains_center(fits.surface(q),middle,middle):box_hits.append((p.name,q.name))
    def tube(x0,x1,y0,y1):
        # Convex hull of two parallel disks (pull segment), extruded on Y.
        n=64;r=.5/math.cos(math.pi/n)
        a=np.arange(n)*math.tau/n
        center_x=np.where(np.cos(a)>=0,x1,x0)
        ring=np.array([center_x+r*np.cos(a),np.zeros(n),14.65+r*np.sin(a)]).T
        vert=np.vstack([ring+[0,y0,0],ring+[0,y1,0]])
        faces=[list(range(n)),list(reversed(range(n,2*n)))]+[[i,(i+1)%n,(i+1)%n+n,i+n] for i in range(n)]
        lo,hi=vert.min(0),vert.max(0);v=vert@R.T+org;tree=BVHTree.FromPolygons(v.tolist(),faces)
        middle=((lo+hi)/2)@R.T+org;hits=[]
        for obj in candidates(lo,hi):
            if tree.overlap(fits.surface(obj)) or fits.contains_center(fits.surface(obj),middle,middle):hits.append(obj.name)
        return sorted(hits)
    plans={}
    for L in [38.7,26.,20.]:
        seated=-2.70+L
        plans[str(L)]={'seated_Y_upper_mm':seated,
                        'pin_and_drawer_full_transverse_stroke':tube(center,center+13.2,-2.70,seated),
                        'straight_approach_closed':tube(center,center,-2.7,seated+L),
                        'straight_approach_open':tube(center+13.2,center+13.2,-2.7,seated+L)}
    return {'keeper_parts_screened':len(drawers),'keeper_external_blockers':box_hits,'pin_diameter_mm':1.00,'circumscribed_sweep_resolution':64,'pin_lengths_mm':plans}
