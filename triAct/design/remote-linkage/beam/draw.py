from pathlib import Path
import json, numpy as np, math
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
from matplotlib.backends.backend_pdf import PdfPages
P=Path(__file__).resolve().parent;A=P/'cad';r=json.loads((A/'parts.json').read_text());n=np.load(A/'parts.npz')
colors={'graphite':(.30,.38,.40),'bronze':(.71,.56,.27),'steel':(.49,.56,.58),'silver':(.60,.68,.69),'rubber':(.24,.29,.29)}
def inset(f,pos,select,axes,direction,xlim,ylim):
    ax=f.add_axes(pos);tri=[];col=[];order=[]
    for o in r:
        if not select(o):continue
        v=n[o['key']+'v'];fac=n[o['key']+'f'];a=v[fac];normal=np.cross(a[:,1]-a[:,0],a[:,2]-a[:,0]);normal/=np.maximum(np.linalg.norm(normal,axis=1)[:,None],1.e-10)
        perp=({0,1,2}-set(axes)).pop();scale=.57+.39*abs(normal[:,perp]);color=np.array(colors[o['material']])*scale[:,None]
        tri.extend(a[:,:,axes]);col.extend(color);order.extend(direction*a[:,:,perp].mean(1))
    ix=np.argsort(order);pc=PolyCollection(np.asarray(tri)[ix],facecolors=np.asarray(col)[ix],edgecolors='face',linewidths=.08,rasterized=True)
    ax.add_collection(pc);ax.set(xlim=xlim,ylim=ylim,aspect='equal');ax.grid(alpha=.13);ax.tick_params(labelsize=7,length=2);ax.set_xlabel('XYZ'[axes[0]]+' (mm)',fontsize=8);ax.set_ylabel('XYZ'[axes[1]]+' (mm)',fontsize=8);return ax
def top(f,i,title,sub):
    f.text(.07,.925,title,size=21,weight='bold',color='#1b3237');f.text(.071,.875,sub,size=10,color='#435e64')
    f.text(.07,.038,'AX08   •   GEMKO STUDY   •   WORLD DIMENSIONS IN MM   •   DO NOT SCALE    /    '+str(i),size=8,color='#557177')
with PdfPages(A/'AX08-fixture-dimensions.pdf') as pdf:
    f=plt.figure(figsize=(11.69,8.27));top(f,1,'Rear mounting and drive stack','The reversible stand clamp is centred at the original Z194 station. Fit the crank to B01 before mounting the tower.')
    inset(f,[.08,.40,.51,.41],lambda o:not ('Photo' in o['name'] or o['name'].startswith(('B06','B07','B08','B09','B10','B11','B12','Collar','Jaw M2'))),[0,2],1,(-43,78),(185,235));f.text(.10,.805,'REAR    /    X–Z',size=10,weight='bold')
    f.text(.62,.77,'Clamp and reaction',size=14,weight='bold');f.text(.62,.72,'Cast side flats at X ±28.00\nPad thickness 0.78 installed\nTwo M3 ties at Y37 and Y79, Z194\nRight jaw captures both 5.5 AF nuts\nB01 mounting holes Ø3.30\nX37 and X44, Z224, axes along Y',size=10,va='top',linespacing=1.6)
    f.text(.09,.30,'Shaft, bush and coupling',size=14,weight='bold');f.text(.09,.255,'Shaft axis X53, Z224. Journal Ø5.976–5.992. Press the GFM-0608-06 into an Ø8.000–8.015 seat.\nThe 6 mm long bush sits at Y87.4–93.4. Set the axial clearance to 0.12–0.34 with the crank fully secured.\nFour cuff ribs grip the Ø16.00 ±0.02 drum between Y94.37 and 105.30. Radius to follower pin is 11.40 ±0.02.\nThe M2 threaded follower has an Ø2.26 shoulder. Finish the B05 cross slot to 2.46 ±0.02. Check for burrs by hand.',size=10,va='top',linespacing=1.55);pdf.savefig(f);plt.close(f)
    f=plt.figure(figsize=(11.69,8.27));top(f,2,'Phototube collar, yoke and stops','The barrel, selector shaft and grip sizes below come from the reference model. Measure the fitted head before machining.')
    inset(f,[.08,.39,.53,.43],lambda o:'Photo' in o['name'] or o['name'].startswith(('B06','B07','B08','B09','B10','B11','B12','Collar','Jaw M2')),[0,2],-1,(-25,65),(255,296))
    f.text(.64,.76,'Fitted head interface',size=14,weight='bold');f.text(.64,.71,'Photo tube Ø30.00; axis (0,−13)\nClamp OD36.2, Z286.2–291.2\nTwo 0.32 mm protective shims\nGrip Ø9.60 × 7.00 long\nRod Ø4.20; model bore Ø4.54\nUpper gland (59,−26,264), axis +Z\nB09 pin Ø2.20, slot 2.39 ±0.02',size=10,va='top',linespacing=1.55)
    f.text(.09,.29,'Motion and assembly checks',size=14,weight='bold');f.text(.09,.245,'A right-hand input of −18° / 0° / +18° gives 0 / 3.347 / 5.957 mm grip travel along +X. The shoe reads a −45° slot.\nMachine both square stems to 2.48 ±0.02 across flats. Finish the mating guides at 2.70 ±0.02.\nBoth M2 adjustable travel stops act at the lower crosshead. Nominal reserve is 0.18 mm outside either commanded endpoint.\nSet both after measuring the real host detents. Verify the actual light path, running force, return and jaw clearance in both directions.',size=10,va='top',linespacing=1.55);pdf.savefig(f);plt.close(f)
