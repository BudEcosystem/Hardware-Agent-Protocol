"""Check the released, flat-base STL and slice every layer without support."""
import argparse,json,sys
from pathlib import Path
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root.parent/"magazine-travel"))
from slice_check import inspect
p=argparse.ArgumentParser();p.add_argument("slicer");args=p.parse_args()
out=inspect(args.slicer,root/"print/rear-radius-shoe.stl",.40,.20,False)
(root/"review/slice.json").write_text(json.dumps(out,indent=2)+"\n")
