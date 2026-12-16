"""Full-scale top-view registration check on a landscape A4 page."""
from pathlib import Path
import json
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, FancyBboxPatch
p=Path(__file__).resolve().parent; j=json.loads((p/"review/geometry.json").read_text())
fig=plt.figure(figsize=(297/25.4,210/25.4));a=fig.add_axes([0,0,1,1],xlim=(0,297),ylim=(0,210),aspect="equal");a.axis("off")
c="#174a48";pencil="#6a787c"
for i,(X,Y) in enumerate(j["foot_centres_mm"]):
    x,y=X+366,Y+33
    if i==1:
        a.add_patch(FancyBboxPatch((x-3.57,y-3.12),7.14,6.24,boxstyle="round,pad=0,rounding_size=3.12",fill=False,ec=c,lw=.8))
    else:a.add_patch(Circle((x,y),3.12 if i==0 else 3.65,fill=False,ec=c,lw=.8))
    a.add_patch(Circle((x,y),2.65,fill=False,ec=pencil,lw=.5,ls="--"))
    for dx,dy in [[1,0],[0,1]]:
        a.plot([x-7*dx,x+7*dx],[y-7*dy,y+7*dy],lw=.35,c="#666666")
    a.text(x+9,y,["Front datum","Front slot","Rear relief","Rear relief"][i],fontsize=7,va="center")
a.plot([28,128],[10,10],lw=1,c=c);a.vlines([28,128],8.5,11.5,lw=.8,color=c)
a.text(78,11.8,"100 mm check bar",ha="center",fontsize=7,color=c)
a.text(28,114,"Loader cover",va="top",fontsize=22,color=c)
a.text(28,103,"Deck registration • actual-size top view",va="top",fontsize=12)
a.text(28,91,"Head spacing is 196 × 168 mm. The operator faces the lower edge.\nPrint at 100% and measure the check bar. Lay the sheet over the deck.\nMatch all four center marks to the existing M3 foot screw heads.",fontsize=9,va="top",linespacing=1.55)
a.text(28,72,"Dashed circles show the 5.30 mm nominal screw heads. Solid outlines\nshow the printed pockets. Check the finished plastic with the real heads.",fontsize=8.5,va="top",linespacing=1.5)
fig.savefig(p/"print/deck-registration-A4.pdf",format="pdf")
