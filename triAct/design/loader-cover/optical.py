"""Render and compare all three seated label frames from the saved covered workstation."""
import argparse,hashlib,json,subprocess,tempfile
from pathlib import Path
import numpy as np
from PIL import Image
parser=argparse.ArgumentParser();parser.add_argument("blender");args=parser.parse_args()
p=Path(__file__).resolve().parent;base=p.parent/"field-workstation"
native=p/"review/Covered-field-workstation.blend"
out={}
with tempfile.TemporaryDirectory() as tmp:
    subprocess.run([args.blender,"-b",str(native),"--python-exit-code","1","-P",str(base/"render.py"),"--","--view","label","--out",tmp],check=True)
    for level in ("4x","10x","40x"):
        name="label-"+level+".png"
        original=np.asarray(Image.open(base/"review"/name).convert("RGB"))
        sample=np.asarray(Image.open(Path(tmp)/name).convert("RGB"))
        diff=np.any(original!=sample,axis=2)
        assert not diff.any(),(name,int(diff.sum()))
        out[level]=dict(width=sample.shape[1],height=sample.shape[0],changed_pixels=int(diff.sum()))
(p/"review/optical.json").write_text(json.dumps(dict(covered_sha256=hashlib.sha256(native.read_bytes()).hexdigest(),seated_labels=out),indent=2)+"\n")
