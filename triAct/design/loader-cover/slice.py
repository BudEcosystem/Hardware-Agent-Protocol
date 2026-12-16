"""Slice the released single-piece shell in its supplied roof-down orientation."""
import argparse,json,sys
from pathlib import Path
p=Path(__file__).resolve().parent
sys.path.insert(0,str(p.parent/"magazine-travel"))
from slice_check import inspect
ap=argparse.ArgumentParser();ap.add_argument("slicer");a=ap.parse_args()
out=inspect(a.slicer,p/"print/loader-cover.stl",.40,.20,True)
(p/"review/slice.json").write_text(json.dumps(out,indent=2)+"\n")
