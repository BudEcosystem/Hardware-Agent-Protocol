"""Draw the fitted and free service-loop routes in the same workstation coordinates."""
from pathlib import Path
import importlib.util
import sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MultipleLocator
P=Path(__file__).resolve().parent
sys.path.insert(0,str(P))
import route
spec=importlib.util.spec_from_file_location("ext_donor",P.parent/"loader-umbilical/layout.py")
old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
theta=route.angle();ref=old.route();rest=route.path(theta);pulled=route.path(theta,16,16)
fig,ax=plt.subplots(figsize=(10.4,4.0),layout="constrained")
fig.set_facecolor("#fbfaf8");ax.set_facecolor("#fbfaf8")
ax.plot(ref[:,0],ref[:,1],color="#6d777b",lw=2,linestyle=(0,(4,3)),label="Original exposed cable")
ax.plot(pulled[:,0],pulled[:,1],lw=1.6,color="#a05820",linestyle=(0,(1,2)),label="Both plugs withdrawn 16 mm")
ax.plot(rest[:,0],rest[:,1],lw=3,color="#146d69",label="Guided cable at rest")
x0,y0=route.CENTRE,route.bottom_y(theta)
ax.scatter([x0],[y0],s=48,marker="D",zorder=4,color="#146d69",edgecolor="white")
ax.annotate("Lift-out shoe",xy=(x0,y0),xytext=(0,-21),textcoords="offset points",ha="center",color="#174947",fontsize=9)
for pt,label,delta in ((route.TRAY,"Loader gland",(8,0)),(route.HUB,"Hub gland",(-3,-11))):
    ax.scatter([pt[0]],[pt[1]],s=22,zorder=4,color="#24383c")
    ax.annotate(label,pt[:2],xytext=delta,textcoords="offset points",ha="left" if delta[0]>0 else "right",va="center",fontsize=9)
ax.set(xlim=(-635,420),ylim=(4,350),xlabel="Workstation X (mm)",ylabel="Rearward Y (mm)")
ax.xaxis.set_major_locator(MultipleLocator(100));ax.yaxis.set_major_locator(MultipleLocator(100))
ax.set_aspect("equal");ax.grid(color="#dbe1e0",linewidth=.6);ax.spines[["right","top"]].set_visible(False)
ax.legend(loc="upper center",bbox_to_anchor=(.5,-.19),frameon=False,ncol=3,fontsize=8.5)
fig.savefig(P/"review/route-comparison.png",dpi=155)
