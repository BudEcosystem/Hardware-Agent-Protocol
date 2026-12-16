"""Compare each regenerated objective label at pixel level to the source image."""
import argparse,hashlib,json
from pathlib import Path
import numpy as np
from PIL import Image
p=argparse.ArgumentParser();p.add_argument("regenerated",type=Path);a=p.parse_args()
here=Path(__file__).resolve().parent
d=here.parent/"field-workstation/review"
out={}
for label in ("4x","10x","40x"):
    n="label-"+label+".png"
    old=np.asarray(Image.open(d/n).convert("RGB"));new=np.asarray(Image.open(a.regenerated/n).convert("RGB"))
    assert old.shape==new.shape
    delta=np.any(old!=new,axis=2)
    assert not np.any(delta),(n,np.sum(delta))
    out[n]=dict(size_px=list(old.shape[1::-1]),changed_pixels=int(delta.sum()),rgb_sha256=hashlib.sha256(old.tobytes()).hexdigest())
native=here/"review/Guided-field-workstation.blend"
(here/"review/label-pixels.json").write_text(json.dumps(dict(guided_sha256=hashlib.sha256(native.read_bytes()).hexdigest(),labels=out),indent=2)+"\n")
