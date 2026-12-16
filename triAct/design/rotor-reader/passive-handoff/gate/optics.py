"""Receiver placement and physical bright targets on the two working mechanisms."""
from math import sin,cos,radians
import cadquery as cq
from cadquery import Vector as V

def add_readers(rows,put,box,cyl,union,bore):
 def polar(s,angle):
  return s.rotate((0,0,0),(0,0,1),angle).translate((-133,-121,0))
 def board(code,s,g,mat,label):put(code,g,s,label,mat)
 mounts=[]
 for idx,(angle,z) in enumerate(((-120,189.875),(-60,186.125)),1):
  # Local +X points outwards. The package optical face is its innermost plane.
  sensor=polar(box(5.5,-1.25,z-1.0,.8,2.5,2.),angle)
  pcb=polar(box(6.3,-2.1,z-1.7,.6,4.2,3.4),angle)
  put(f'W{idx}A','fixed',sensor,'VCNT2020 true shutter endpoint '+str(idx),'dark')
  put(f'W{idx}B','fixed',pcb,'Endpoint head substrate '+str(idx),'board')
  # Tiny unit is retained by two lateral rails and a back seat with
  # cable relief; tabs stop the board from escaping radially.
  support=polar(union(box(6.9,-2.60,z-2.03,.9,5.2,4.06),
                      box(6.28,-2.60,z-1.82,1.0,.39,3.64),
                      box(6.28,2.21,z-1.82,1.0,.39,3.64),
                      box(6.29,-2.55,z-2.09,.88,5.10,.35)),angle)
  mounts.append(support)
  # Branch outward from the case, clear the moving shaft/shoulder.
  angle_r=radians(angle)
  p=( -133+7.37*cos(angle_r), -121+7.37*sin(angle_r),z)
  q=(p[0],-131.02,z);w=V(*q)-V(*p)
  mounts.append(cq.Solid.makeCylinder(.7,w.Length,V(*p),w.normalized()))
 # Bridge behind the face of the cassette. Support fixed from the single
 # stationary bearing structure via the motor frame's original left cheek.
 mounts.extend([box(-137.35,-131.75,184.5,8.60,1.55,6.15),
               box(-137.30,-131.62,172.27,1.4,1.36,18.1),
               box(-137.3,-131.6,172.10,2.80,11.0,1.42)])
 # Compression bolt witness (faces -X). A bright face on the actual spring shuttle
 # yields a direct LOCK reading independently of servo motion.
 put('W3A','fixed',box(-118.05,-84.76,178.,.8,2.5,2.),'VCNT2020 lock-pin reader','dark')
 put('W3B','fixed',box(-117.25,-85.61,177.30,.6,4.2,3.4),'Lock head substrate','board')
 mounts.extend([box(-116.65,-86.01,177.05,.80,5.0,4.0),
                box(-116.55,-82.25,177.4,.96,8.2,1.7),
                box(-125.08,-75.95,177.4,9.4,1.7,1.7)])
 fixed=union(rows['G10']['shape'],*mounts);rows['G10']['shape']=bore(fixed,-120,-76.24,176.9,.72,3.15,(0,1,0))
 # Engrave/mask these two targets; body material itself is not an extra sticking-out plate.
 put('W3T','bolt',box(-118.70,-84.01,178.25,.018,1.0,1.50),'Lock pin bright patch','bright')
 put('W4T','head',box(-110.84,-97.72,156.70,6.76,1.38,.018),'Dock key bright patch','bright')
 # Station camera remains fixed across all six index heights. A slim removable
 # clamp uses two screws in the fixed X-rail end support. Its outer tower is off
 # the carriage Y lane. The short nose overhangs the key only near its free end.
 put('W4A','base',box(-111.25,-98.,157.35,2.50,2.,.80),'VCNT2020 captured key reader','dark')
 put('W4B','base',box(-112.10,-98.70,158.15,4.20,3.40,.60),'Captured-key head substrate','board')
 frame=union(box(-146.,-94.35,118.5,16.1,2.85,5.1),
    box(-142.7,-96.35,120.5,43.7,2.40,3.50),
    box(-102.25,-96.35,120.6,3.20,2.40,39.40),
    box(-112.45,-97.9,158.88,13.4,2.48,1.20),
    box(-112.45,-98.88,158.75,4.90,3.85,1.08))
 for i,x in enumerate((-142.9,-133.1),1):
  frame=bore(frame,x,-94.04,120.1,1.05,2.69,(0,1,0))
  fast=union(cyl(x,-93.98,120.1,.96,6.58,(0,1,0)),cyl(x,-95.43,120.1,1.68,1.60,(0,1,0)))
  put('W5'+str(i),'base',fast,'Fixed key-reader M2 screw '+str(i),'steel')
 put('W50','base',frame,'Fixed key proof head support','aluminium')
