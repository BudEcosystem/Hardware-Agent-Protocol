"""Create the steel tool's dimensioned shop and service reference in mm."""
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon, Arc
import key as k

HERE=Path(__file__).resolve().parent
v,_=k.solid()
fig, (side, end)=plt.subplots(2,1,figsize=(8.3,9),gridspec_kw={'height_ratios':[1.6,1]})
fig.subplots_adjust(left=.10,right=.94,bottom=.16,top=.82,hspace=.54)
fig.text(.10,.941,'HD44 jackscrew offset key',size=24,weight='bold',color='#223645')
fig.text(.10,.90,'One piece  /  3 mm diameter formed steel  /  dimensions in millimetres',size=11)
blue='#285575'
def dim(ax,a,b,text,offset=(0,0)):
    ax.annotate('',xy=b,xytext=a,arrowprops=dict(arrowstyle='<->',lw=1.0,color=blue,shrinkA=0,shrinkB=0))
    p=(np.array(a)+np.array(b))/2+offset
    ax.text(*p,text,ha='center',va='center',size=10,color=blue,bbox=dict(facecolor='white',edgecolor='none',pad=1))

for ax in (side,end):
    ax.set_aspect('equal')
    ax.axis('off')
# Exact silhouette of this member through its center plane. S is normal to the cap.
s=np.array([-.8,.4,3.3,6])
r=np.array([1.4,1.4,1.5,1.5])
a=np.linspace(0,np.pi/2,65)
c=np.c_[3*(1-np.cos(a)),6+3*np.sin(a)]
n=np.c_[np.cos(a),-np.sin(a)]
contour=np.vstack((np.c_[-r,s],c-1.5*n,[21,10.5],[21,7.5],(c+1.5*n)[::-1],np.c_[r,s][::-1]))
side.add_patch(Polygon(contour,closed=True,fc='#e0eaf0',ec=blue,lw=1.3))
side.plot([-3,3],[0,0],':',color='#65828f')
side.plot([0,0],[6.4,-3.8],':',color='#65828f')
for x in [0,21]:side.plot([x,x],[11,14.5],lw=.6,color=blue)
dim(side,(0,13.0),(21,13.0),'21.00')
dim(side,(-4.7,-.8),(-4.7,9.0),'9.80',(-1.3,0))
side.annotate('Bend R3.00 to centerline',xy=(.87,8.12),xytext=(4.5,3.7),size=10,arrowprops={'arrowstyle':'->','color':blue})
side.annotate('Ø3.00 stock',xy=(12,10.45),xytext=(13,16.4),size=10,arrowprops={'arrowstyle':'->','color':blue})
side.text(-1.6,-3,'Tip below nominal head plane 0.80',size=9)
side.set(xlim=(-8,25),ylim=(-4.2,18))
end.add_patch(Polygon([(-1.4,-.32),(1.4,-.32),(1.4,.32),(-1.4,.32)],fc='#e0eaf0',ec=blue))
for x in [-1.4,1.4]:end.plot([x,x],[.37,.89],lw=.6,color=blue)
dim(end,(-1.4,.75),(1.4,.75),'2.80')
dim(end,(1.82,-.32),(1.82,.32),'0.64',(.35,0))
end.text(-1.4,-.65,'Ground tip, viewed along screw axis',fontsize=10)
end.text(-1.4,-.91,'Parallel working length 1.20. Blend into round stock over 2.90.',fontsize=9)
end.set(xlim=(-2.1,2.9),ylim=(-1.1,1.12))
fig.text(.10,.104,'Clock the wide edge parallel to the handle. Round the handle end and deburr the drive faces.',fontsize=10)
fig.text(.10,.077,'Proof-test the selected steel and finished blade with the purchased jackscrew before field use.',fontsize=10)
fig.text(.10,.047,'Supplied as a nominal machining reference. Confirm the actual slot accepts the finished blade.',fontsize=9,color=blue)
fig.savefig(HERE/'review/offset-key.pdf',metadata={'Title':'HD44 offset jackscrew key · dimensional study'})
