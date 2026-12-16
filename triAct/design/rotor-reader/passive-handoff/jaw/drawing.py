"""Assembly/inspection drawing, exact projected native metal dimensions (mm)."""
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Circle,Arc,Rectangle,Polygon
import numpy as np,math
from pathlib import Path
P=Path(__file__).resolve().parent
fig,ax=plt.subplots(2,2,figsize=(11.7,8.3));fig.subplots_adjust(left=.07,right=.94,bottom=.10,top=.865,hspace=.39,wspace=.25)
fig.text(.07,.94,'JH1   |   Passive slide retention',fontsize=21,weight='bold',color='#202e37')
fig.text(.07,.900,'Assembly and first-article inspection     •     mm     •     21 November 2026     •     Prototype',size=9,color='#48606d')
def init(a,title):
 a.set_title(title,loc='left',size=12,weight='bold',pad=7);a.set_aspect('equal');a.grid(alpha=.12)
 a.spines[['right','top']].set_visible(False);a.tick_params(labelsize=7)
a=ax[0,0];init(a,'A  •  Looking along the selector axis')
a.add_patch(Circle((0,0),11.79,facecolor='#e6e8e7',edgecolor='#253d46'))
ang=np.linspace(-math.asin(.4),0,80);u=-10*np.cos(ang);v=-10*np.sin(ang)
a.plot(u,v,c='white',lw=7)
for x,y in [(u[0],v[0]),(u[-1],v[-1])]:a.add_patch(Circle((x,y),1.565,fc='white',ec='#46686a'))
for y in [-5,5]:a.add_patch(Circle((0,y),.9,color='#bd653a'))
a.add_patch(Circle((0,0),1.8,color='#616e7a'));a.plot([0,0],[-5,5],c='#585957',lw=1)
a.annotate('2 × Ø3.13 ports\nR10, 23.578°',(-9.8,2),(-20,8),arrowprops={'arrowstyle':'->'},fontsize=8)
a.annotate('1.74 slot\nØ1.30 key neck',(-9.85,1.7),(-21,-7),arrowprops={'arrowstyle':'->'},fontsize=8)
a.set(xlim=(-22,13),ylim=(-13,13),xlabel='Y relative to shaft',ylabel='Z relative to shaft')
a=ax[0,1];init(a,'B  •  Key exchange, partial rotation')
a.add_patch(Rectangle((-70,-1.565),1.6,3.13,fc='#e6e8e7',ec='#253d46'))
a.add_patch(Rectangle((-71.45,-1.46),1.30,2.92,fc='#b88758'));a.add_patch(Rectangle((-70.15,-.65),3.,1.30,fc='#b88758'))
a.add_patch(Rectangle((-75,-1.46),3.55,2.92,fc='#65788a'))
a.annotate('Spring bolt',(-74,.6),(-75,3.4),arrowprops={'arrowstyle':'->'},fontsize=8)
a.annotate('Stop throat at −70.00',(-70,1.5),(-72,4.6),arrowprops={'arrowstyle':'->'},fontsize=8)
a.annotate('Mushroom back at −70.15',(-70.15,-1.42),(-75.8,-3.5),arrowprops={'arrowstyle':'->'},fontsize=8)
a.set(xlim=(-76.2,-65.5),ylim=(-4.4,5.5),xlabel='World X at full stage seat',ylabel='Radius about key')
a=ax[1,0];init(a,'C  •  Positive vertical grip at glass heel')
a.add_patch(Rectangle((-37.2,155.64),22,1,fc='#c8dee4',ec='#687e8c'));a.add_patch(Rectangle((-36.70,155.40),1.80,.24,color='#b88758'));a.add_patch(Rectangle((-28.76,155.40),1.21,.24,color='#b88758'))
a.add_patch(Rectangle((-36.68,156.64),.82,.16,color='#566e69'))
a.annotate('Upper spring shoe\n≥0.135 N each',(-36.2,156.8),(-39,160),arrowprops={'arrowstyle':'->'},fontsize=8)
a.annotate('Twin lands, loaded coplanarity ≤0.006',(-28.2,155.41),(-38,152.3),arrowprops={'arrowstyle':'->'},fontsize=8)
a.set(xlim=(-39,-17),ylim=(150.8,161.8),xlabel='World X at stage',ylabel='World Z')
a=ax[1,1];a.axis('off');a.set_title('D  •  Receiving checks',loc='left',size=12,weight='bold')
lines=['Tool: cassette removed for its three cheek insert bores.','Handoff: gauge each key at full registered shelf and stage.','Travel: both port endpoints hold with J11 disconnected.','Float: masked bolt retraction 2.95, full projection 1.50.','Source cut: shutter/clip open with bolt fully displaced.','Seated spring 6.50–8.00 N, pad stroke ≤0.90.','Glass cut: µ ≥0.40, acceleration incl. stop ≤0.20 m/s².','Support: heel clamp, flatness and every stock label checked.']
for i,t in enumerate(lines):a.text(.01,.91-.10*i,t,fontsize=8.8,transform=a.transAxes)
fig.text(.07,.038,'Use the metric STEP kit and native finished fingers for part geometry. The numerical proof is conditional on the receiving gauges and full loaded cut test.',size=8,color='#40575e')
fig.savefig(P/'review/JH1-inspection.pdf');plt.close(fig)
