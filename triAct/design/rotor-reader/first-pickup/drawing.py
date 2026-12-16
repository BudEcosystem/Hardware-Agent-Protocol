"""Dimensioned engineering review sheet for physical measurements and keeper RFQ."""
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, Polygon
P=Path(__file__).resolve().parent
fig=plt.figure(figsize=(11.69,8.27),facecolor='white')
fig.text(.055,.936,'First-pickup cassette throat',fontsize=22,weight='bold',color='#193338')
fig.text(.055,.895,'FP01 / FP04   •   FIRST ARTICLE DIMENSIONS IN mm   •   QUOTE AND FIT CHECK',fontsize=9,color='#366d72')
def panel(pos,title,xlim,ylim):
 a=fig.add_axes(pos);a.set_aspect('equal');a.set_xlim(*xlim);a.set_ylim(*ylim)
 a.set_title(title,fontsize=11,loc='left',fontweight='bold',pad=10);a.tick_params(labelsize=7,length=2,color='#89999b')
 a.grid(color='#cbd4d2',alpha=.48,lw=.5);a.spines[['right','top']].set_visible(False);return a
def rect(a,x,y,w,h,c,alpha=1):
 a.add_patch(Rectangle((x,y),w,h,facecolor=c,edgecolor=c,lw=1,alpha=alpha))
a=panel([.06,.50,.47,.30],'A   Shelf at Z156, plan',(-43,44),(-20,20))
rect(a,-37.5,-12.5,75,25,'#bdd4cc',.74)
for sign in (-1,1):
 pts=[(-11.5,12.985),(-10.35,12.590),(35.10,12.590),(36.10,12.985),(36.10,13),(-11.5,13)]
 a.add_patch(Polygon([(x,sign*y) for x,y in pts],closed=True,edgecolor='#126b73',facecolor='#126b73',lw=1.7))
rect(a,-38.32,8.45,.60,1.50,'#bf623e')
for y in (-9.6,5.4):rect(a,-40,y-1.35,2.5,2.7,'#193338')
a.axvline(37.90,ymin=.19,ymax=.81,c='#193338',lw=1.5);a.set_xlabel('Local cassette X, opening at left',fontsize=8);a.set_ylabel('Local Y',fontsize=8)
a.text(4,-3,'75 × 25 × 1 nominal',fontsize=8,ha='center');a.text(5,15,'Nominal throat 25.18',fontsize=8,ha='center')
b=panel([.642,.45,.28,.38],'B   Two fixed tines, X–Z section',(-43,-24),(105,201))
b.set_anchor('W')
for y in (111.6,161.72):
 top=151.70 if y<150 else 196.65
 pts=[(-40,y),(-38.35,y),(-37.50,y+1.30),(-37.50,top-1.30),(-38.35,top),(-40,top)]
 b.add_patch(Polygon(pts,ec='#193338',fc='#387b80',lw=.6))
for z in (133.5,141,148.5,156,163.5,171):rect(b,-37.5,z-.5,13,1,'#87a99a')
b.axhline(156,c='#df7340',lw=.8,ls='--');b.set_xlabel('Local X',fontsize=8);b.set_ylabel('World Z, No. 04 indexed',fontsize=8)
fig.text(.766,.64,'Tines at Y −9.60 and +5.40\nEach 2.70 wide × 2.50 thick\nOpen gap 151.70 to 161.72\nEnds lead 0.85 in 1.30\nMounts on fixed base',fontsize=9,linespacing=1.5)
fig.text(.055,.392,'Shop interfaces to gauge',fontsize=13,weight='bold',color='#193338')
fig.text(.055,.341,'FP01   Stainless keeper with under-deck backing plate. Four M3 × 20, hole pattern 23.00 × 9.80.\n'
        'FP04   Twelve tapered guide strips, matched by shelf. Nominal build 0.410 per side. Gauge the finished\n'
        '             throat 25.14–25.21 across at least 44.50. Inspect slide widths 24.90–25.10 and lengths 74.90–75.10.',fontsize=9,va='top',linespacing=1.55)
fig.text(.055,.207,'Gate and loss-of-power test',fontsize=13,weight='bold',color='#193338')
fig.text(.055,.164,'A closed gate retains the aligned stock from X −37.72, with the distal stop at +37.90. The open mouth has\n'
        'no selected-slide front stop. At a 30 mm partial withdrawal, an unpowered return overlaps the slide by\n'
        '0.60 × 1.50 × 1.00. Fixture-test the passive hold-open and independent glass support before any live run.',fontsize=9,va='top',linespacing=1.48)
fig.text(.055,.040,'FP–01   /   engineering comparison   /   references at cassette center (world X−80, Y−144)   /   diagram views are enlarged independently',fontsize=8,color='#507579')
fig.savefig(P/'review/Throat-study.pdf');plt.close(fig)
