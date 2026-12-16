from pathlib import Path
import bpy,sys
P=Path(__file__).resolve().parent;sys.path.insert(0,str(P));import patch
source=P.parents[1]/'service-fit/workstation/review/Low-play-workstation.blend';bpy.ops.wm.open_mainfile(filepath=str(source))
patch.apply()
bpy.context.preferences.filepaths.save_version=0
dest=Path(sys.argv[sys.argv.index('--')+1]) if '--' in sys.argv else P/'review/Beam-selector-workstation.blend'
bpy.ops.wm.save_as_mainfile(filepath=str(dest),compress=True)
