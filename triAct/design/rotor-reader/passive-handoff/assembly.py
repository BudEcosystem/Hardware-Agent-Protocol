"""Commissioning build: reopen the independent first-pickup donor and compose both devices."""
from pathlib import Path
import argparse,hashlib,importlib.util,sys
import bpy
P=Path(__file__).resolve().parent

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--output',type=Path,required=True);ap.add_argument('--gate-only',action='store_true');ap.add_argument('--timeline',action='store_true')
 o=ap.parse_args(sys.argv[sys.argv.index('--')+1:])
 gate=load('passive_gate',P/'gate/model.py')
 assert hashlib.sha256(gate.BASE.read_bytes()).hexdigest()==gate.BASE_SHA
 bpy.ops.wm.open_mainfile(filepath=str(gate.BASE));gate.apply()
 if not o.gate_only:
  jaw=load('passive_jaw',P/'jaw/jaw_model.py');jaw.apply()
 s=bpy.data.scenes[gate.SNAME];bpy.context.window.scene=s
 if o.timeline:load('workstation_handoff_motion',P/'motion.py').apply(s)
 s['passive_gate_receipt']='Physical output, two-channel shutter and independent cassette jaw-state interlock. Inspect power-cut receipt.'
 s.frame_set(350);bpy.context.preferences.filepaths.save_version=0
 o.output.parent.mkdir(exist_ok=True,parents=True);bpy.ops.wm.save_as_mainfile(filepath=str(o.output.absolute()),compress=True)
if __name__=='__main__':main()
