"""Long-radius antirotation flat active only while a shutter toe can meet glass."""
import cadquery as cq
def add(rows,put,box,cyl,union):
 # Straight ground tip 1.80 mm between X faces, +Y from the journal. The
 # wheel and this limb can be cut in one setup and finish-ground after joining.
 fin=union(cyl(-133,-121,190.50,1.46,4.68),box(-133.90,-121.25,194.50,1.80,24.00,.76))
 rows['G15']['shape']=union(rows['G15']['shape'],fin)
 # At small h the flat faces run in a 1.84 mm straight slot. A flared
 # entry lets the cam locate the limb before it reaches the glass height.
 near=-133.92;far=-132.08
 a=[(near-1.50,193.02),(near-.78,193.02),(near,193.55),(near,197.55),(near-1.50,197.55)]
 b=[(far+1.50,193.02),(far+.78,193.02),(far,193.55),(far,197.55),(far+1.50,197.55)]
 ears=[cq.Workplane('XZ',origin=(0,-97.35,0)).polyline(p).close().extrude(2.70).val() for p in (a,b)]
 support=union(*ears,box(-135.41,-100.05,196.25,12.42,2.70,1.44),box(-125.0,-106.1,189.7,1.8,2.20,7.95),box(-125.0,-105.90,196.30,1.8,8.0,1.32))
 rows['G10']['shape']=union(rows['G10']['shape'],support)
