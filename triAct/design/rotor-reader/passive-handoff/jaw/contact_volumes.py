"""Reconstruct actual closed native meshes in Manifold and measure finite solid intersections."""
from pathlib import Path
import argparse,json
import numpy as np
import manifold3d as mf
P=Path(__file__).resolve().parent
def solid(v,f):
    # Blender splits vertices at per-surface seams of analytic STEP faces.
    uv,ix=np.unique(np.round(v,5),axis=0,return_inverse=True)
    ix=ix.reshape(-1);f=ix[f]
    keep=np.logical_and(f[:,0]!=f[:,1],np.logical_and(f[:,1]!=f[:,2],f[:,0]!=f[:,2]))
    mesh=mf.Mesh(np.ascontiguousarray(uv.astype(np.float32)),np.ascontiguousarray(f[keep].astype(np.uint32)))
    mesh.merge();return mf.Manifold(mesh)
def main():
    ap=argparse.ArgumentParser();ap.add_argument('screen',type=Path);ap.add_argument('data',type=Path);ap.add_argument('out',type=Path);args=ap.parse_args()
    sc=json.loads(args.screen.read_text());z=np.load(args.data);ind=json.loads(args.data.with_suffix('.json').read_text());by={}
    for k,n in ind.items():by.setdefault(k.split('_')[0],{})[n]=k
    result={};failures={}
    pairs={**sc['source_intersections'],**sc['kit_intersections']}
    for fr,items in by.items():
      cache={}
      def make(n):
        if n not in cache:
            k=items[n];cache[n]=solid(z[k+'v'],z[k+'f'])
        return cache[n]
      for name,scope in pairs.items():
        if not(scope[0]<=int(fr)<=scope[1]):continue
        a,b=name.split(' <> ')
        if a not in items or b not in items:continue
        aa=make(a);bb=make(b)
        for label,ss in ((a,aa),(b,bb)):
            if ss.status()!=mf.Error.NoError:failures[label]=str(ss.status())
        if aa.status()!=mf.Error.NoError or bb.status()!=mf.Error.NoError:continue
        volume=(aa^bb).volume()
        if volume>1e-5:
            r=result.setdefault(name,[0.,None]);r[:]=max([volume,int(fr)],r,key=lambda pair:pair[0])
    args.out.write_text(json.dumps({'saved_native_sha256':sc['native_sha256'],'full_volume_positive_mm3_and_example_frame':result,'invalid_manifold_inputs':failures},indent=2)+'\n')
if __name__=='__main__':main()
