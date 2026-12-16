"""Run the same qualified nine-station pad paths on the installed scene of the reopened pickup file."""

import runpy
import sys
from pathlib import Path
import numpy as np
import bpy

P = Path(__file__).resolve().parent
bpy.context.window.scene = bpy.data.scenes["Cabled Gemko field workstation"]
sys.path.insert(0, str(P.parent / "remote-linkage"))
import hand_access as hand

hand.station.stationdata = lambda: {
    n: (
        n,
        np.array(o.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world),
    )
    for n, o in hand.station.stations().items()
}
fr = 350
if "--" in sys.argv:
    fr = int(sys.argv[sys.argv.index("--") + 1])
sys.argv = [
    sys.argv[0],
    "--",
    "--frame",
    str(fr),
    "--require-all",
    "--out",
    str(P / "review" / f"hand-{fr}.json"),
]
runpy.run_path(str(P.parent / "stage-drive/hand_check.py"), run_name="__main__")
