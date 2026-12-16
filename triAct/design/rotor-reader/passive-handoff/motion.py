"""Reference slot-04 dry visits and handoffs in frames 400..694 of the editable workstation."""
from pathlib import Path
import bpy
# Named physical states. Clip opening is a local movement of the existing donor.
# x, Y-travel (mm), far-jaw spread (0 gripped/2 open), shutter lift,
# clip displacement, and glass datum (stage / cassette / carried).
KEYS=[
 (400,-174.,0,2,0,0,'stage','Glass seated on stage'),
 (410,-174.,-112,2,0,0,'stage','Select empty shelf; X clear'),
 (422,-80.,-112,2,0,0,'stage','Dry head enters empty closed shelf'),
 (428,-80.,-112,2,3.75,0,'stage','Open shutter at full dock'),
 (441,-174.,-112,2,3.75,0,'stage','Lock open; dry head clears'),
 (454,-174.,0,2,3.75,0,'stage','Approach stage'),
 (466,0.,0,2,3.75,0,'stage','Open jaw at stage'),
 (470,0.,0,0,3.75,0,'stage','Jaw grips'),
 (474,0.,0,0,3.75,-1.4,'carried','Open existing stage clip'),
 (491,-174.,0,0,3.75,-1.4,'carried','Loaded head withdraws'),
 (495,-174.,0,0,3.75,0,'carried','Close empty stage'),
 (508,-174.,-112,0,3.75,0,'carried','Loaded head enters cassette lane'),
 (523,-80.,-112,0,3.75,0,'carried','Glass seats on selected shelf'),
 (529,-80.,-112,0,0,0,'carried','Close shutter with jaw gripped'),
 (534,-80.,-112,2,0,0,'cassette','Open jaw after destination support'),
 (549,-174.,-112,2,0,0,'cassette','Stored slide; dry head clear'),
 (565,-80.,-112,2,0,0,'cassette','Dry head approaches closed stock'),
 (569,-80.,-112,0,0,0,'carried','Positive jaw grip before gate'),
 (575,-80.,-112,0,3.75,0,'carried','Open shutter'),
 (589,-174.,-112,0,3.75,0,'carried','Loaded withdrawal with gate latched'),
 (602,-174.,0,0,3.75,0,'carried','Loaded side transfer to stage'),
 (606,-174.,0,0,3.75,-1.4,'carried','Open stage receiver'),
 (623,0.,0,0,3.75,-1.4,'carried','Glass seated at stage'),
 (627,0.,0,0,3.75,0,'stage','Close stage clip'),
 (632,0.,0,2,3.75,0,'stage','Open jaws after stage proves closed'),
 (646,-174.,0,2,3.75,0,'stage','Dry head clears stage'),
 (660,-174.,-112,2,3.75,0,'stage','Return dry to original empty shelf'),
 (675,-80.,-112,2,3.75,0,'stage','Dock to close shutter'),
 (681,-80.,-112,2,0,0,'stage','Shutter closed and empty'),
 (694,-174.,-112,2,0,0,'stage','Dry head parked; index can be permitted')]
def linear(action):
 if action:
  for f in action.fcurves:
   for k in f.keyframe_points:
    if k.co.x>=399:k.interpolation='LINEAR'
def apply(scene):
 o=bpy.data.objects;names=('Slide transfer X','Slide transfer Y','Slide jaw near','Slide jaw far','Cassette • retaining comb','Slide retainer flexure','Specimen slide on stage','Dock motion | glass')
 for fr,x,y,jaw,gate,clip,custody,event in KEYS:
  scene.frame_set(fr)
  if custody=='stage':gx,gy=0.,-32.
  elif custody=='cassette':gx,gy=-80.,-144.
  else:gx,gy=x,-32.+y
  values=((x,0,0),(0,y,0),(0,-jaw,0),(0,jaw,0),(0,0,gate),(0,clip,0),(gx,gy,156.),(.4 if custody=='cassette' else .30,.23 if custody=='stage' else 0.,0.))
  for n,v in zip(names,values):
   a=o[n];a.location=v;a.keyframe_insert('location',frame=fr)
  scene.timeline_markers.new(event,frame=fr)
 for n in names:linear(o[n].animation_data.action)
 scene.frame_preview_start=400;scene.frame_preview_end=694;scene.frame_end=max(scene.frame_end,694)
