"""Slice both released STLs and extract support-inclusive PETG/time at a real bed size."""
import argparse,json,sys
from pathlib import Path
P=Path(__file__).resolve().parent
sys.path.insert(0,str(P.parent/'magazine-travel'));from slice_check import inspect
sys.path.insert(0,str(P.parent/'loader-cable-guide'));import print_cost
ap=argparse.ArgumentParser();ap.add_argument('slicer');a=ap.parse_args()
out=[]
for name,support in [('objective-base',True),('objective-lid',False)]:
    stl=P/'print'/(name+'.stl');trial=inspect(a.slicer,stl,.40,.20,support)
    print_cost.JOBS[name]=(P,stl.name,support)
    sys.argv=[sys.argv[0],a.slicer,name];print_cost.main()
    cost=P/'review/print-consumption.json';trial['cost_job']=json.loads(cost.read_text());cost.unlink()
    out.append(trial)
(P/'review/slices.json').write_text(json.dumps(out,indent=2)+'\n')
