"""The far-side traveling jaw physically deploys this second, open-exit-only key."""
def add(rows,put,box,cyl,union,bore):
 from geometry import SLOTS
 x=-126.0
 zoff=7.70
 # Keep the bottom of these milled blind slots continuous, so the islands are
 # carried by the plate. There is purposely no X exit at the CLOSED level.
 plate=box(-137.05,-104.85,138.0,13.68,2.85,49.70)
 for z in SLOTS:
  z+=zoff
  plate=plate.cut(box(x-.84,-104.15,z-.77,1.68,2.4,5.29))
  plate=plate.cut(box(-137.25,-104.15,z+3.75-.77,12.09,2.4,1.54))
 rows['G01']['shape']=union(rows['G01']['shape'],plate,box(-135.8,-104.35,185.60,9.3,4.50,1.85))
 # The 0.70 stainless link at the actuating pin is hardened or flanged outside
 # its captured bore. The long arm sits under two gauged fixed-height bridges.
 link=union(cyl(-143.60,-129.70,163.35,1.62,.70),
    box(-144.62,-129.78,163.35,2.04,33.40,.70),
    box(-144.55,-98.00,163.35,19.33,1.62,.70),
    box(x-.785,-103.67,163.08,1.57,7.12,1.24))
 link=bore(link,-143.60,-129.70,163.19,.835,1.10)
 put('G17','jaw',link,'Grip-only interlock tied to the far jaw','stainless')
 for i,xx in enumerate((-139.92,-132.35),1):
  guide=union(box(xx,-98.18,160.30,1.90,6.32,1.0),
    box(xx,-99.00,163.05,1.90,6.72,.22),box(xx,-99.00,164.15,1.9,6.72,.53),
    box(xx,-99.00,161.00,1.90,.59,3.40),box(xx,-92.83,160.45,1.90,.55,4.08),
    box(xx,-99.00,160.60,1.9,1.65,.63))
  rows['G12']['shape']=union(rows['G12']['shape'],guide)

