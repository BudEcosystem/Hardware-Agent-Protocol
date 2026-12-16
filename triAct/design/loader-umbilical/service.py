"""Bound all intermediate rigid plug withdrawal positions against installed surroundings."""
import hashlib
import json
from pathlib import Path
import sys

import bpy
import numpy as np

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from verify import MODEL,dry,locate
from layout import N,U,Z,ORIGIN

def triangulated_radius(tri):
    """Minimum distance to origin in a projected filled triangle, including degenerate faces."""
    v=np.roll(tri,-1,axis=1)-tri
    length2=np.einsum("ijk,ijk->ij",v,v)
    t=-np.einsum("ijk,ijk->ij",tri,v)/np.maximum(length2,1e-25)
    foot=tri+np.clip(t,0,1)[:,:,None]*v
    d=np.sqrt(np.min(np.einsum("ijk,ijk->ij",foot,foot),axis=1))
    signed=tri[:,:,0]*v[:,:,1]-tri[:,:,1]*v[:,:,0]
    area=abs(signed.sum(axis=1))
    covered=(area>1e-10)&((signed.min(axis=1)>=0)|(signed.max(axis=1)<=0))
    d[covered]=0
    return d

def check():
    scene=bpy.context.scene;scene.frame_set(1)
    parts=dry.gathered()
    for p in parts:
        p["collection"]=locate(p)
        p["service_envelope"]=dry.envelope(p)
    evidence={}
    for end,group in (("Hub","Hub male plug"),("Tray","Tray female plug")):
        bodies=[p for p in parts if p["collection"]==group]
        stand=[p for p in parts if p["collection"] is None or p["collection"]=="Tray mounting kit"]
        assert len(bodies)>20
        minimum=(1000,"","")
        axial_min=(1000,"","")
        exact_pairs=0
        for b in bodies:
            w=b["v"]-ORIGIN[end]
            t=w@N[end];r=np.hypot(w@U[end],w@Z).max()
            swept=np.array([np.minimum(b['lo'],b['lo']+16*N[end]),np.maximum(b['hi'],b['hi']+16*N[end])])
            for a in stand:
                gap=dry.gap(swept,a['service_envelope'][0])
                if gap>2:
                    minimum=min(minimum,(gap,b["name"],a["name"]))
                    continue
                assert not a['service_envelope'][1]
                v=a["v"]-ORIGIN[end]
                tau=(v@N[end])[a["f"]]
                intersects=(tau.min(axis=1)<t.max()+16+1e-4)&(tau.max(axis=1)>t.min()-1e-4)
                if not intersects.any():
                    # A shape can overlap in all three coordinates while individual
                    # triangle slabs retain axial clearance through the entire sweep.
                    separation=np.maximum(t.min()-tau.max(1),tau.min(1)-(t.max()+16))
                    axial_min=min(axial_min,(float(separation.min()),b["name"],a["name"]))
                    continue
                tri=np.stack([v@U[end],v@Z],axis=1)[a["f"][intersects]]
                radial=float(triangulated_radius(tri).min()-r)
                exact_pairs+=1
                assert radial>.01,(end,b["name"],a["name"],radial)
                minimum=min(minimum,(radial,b["name"],a["name"]))
        assert minimum[0]>.01 and axial_min[0]>.01
        evidence[end]=dict(collision_free_axial_travel_mm=[0,16],host_triangle_projection_pairs=exact_pairs,
                            projected_radial_or_box_gap_mm=minimum,axial_slab_gap_mm=(
                               axial_min if axial_min[1] else None))
    dest=(HERE/"review/rigid-service.json" if "--output" not in sys.argv else Path(sys.argv[sys.argv.index("--output")+1]))
    native=Path(bpy.data.filepath)
    assert native==MODEL or scene.collection.get("field_merge_sources")
    dest.write_text(json.dumps(dict(native_sha256=hashlib.sha256(native.read_bytes()).hexdigest(),
                                  scope="Rotation-independent circular overbound of each removable part over its full service stroke, versus all host triangles in matching axial slabs. Intentional internal connector mating is checked separately.",ends=evidence),indent=2)+"\n")
    print(evidence)

if __name__=="__main__":
    check()
