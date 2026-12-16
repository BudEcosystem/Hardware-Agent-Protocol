"""Mechanical gauge surfaces for the electrical head and FMA daughter assembly."""
import cadquery as cq
def add_parts(add,box,cyl,hole,joint):
    # Spring force is received straight above the revised spring eye. Side
    # cheeks remain free in Z, with a secondary shoulder for overload.
    frame=joint(box(-60.1,-38.55,194.9,9.4,1.15,5.1),
               box(-60.1,-26.60,194.9,9.4,1.15,5.1),
               box(-60.15,-38.55,194.98,2.05,13.10,2.0),
               box(-60.1,-34.0,196.81,3.8,4.0,1.19),
               box(-56.69,-35.54,197.52,6.4,7.08,.48),
               box(-56.9,-38.3,194.95,5.8,1.70,1.75),
               box(-56.9,-27.40,194.95,5.8,1.70,1.75))
    frame=hole(frame,-54.49,-32.,196.55,.60,2.65,(0,0,1))
    for dx,dy in ((-1.70,-2.80),(1.70,2.80),(-1.70,2.80),(1.70,-2.80)):
        frame=hole(frame,-53.6+dx,-32+dy,196.7,.83,1.7,(0,0,1))
    frame=frame.cut(box(-54.25,-31.28,197.31,1.30,.86,.8))
    add('15 stainless sensor backing and safety stops','head',frame)
    # Five x five Honeywell package (sphere centre offset .89 supplied by
    # electrical design). Keep support under the board beneath the sensor.
    board=hole(box(-56.60,-35.50,198.01,6.0,7.0,.80),-54.49,-32.,197.89,.225,1.1,(0,0,1))
    body=box(-56.10,-34.50,198.81,5.,5.,2.15)
    ball=cq.Solid.makeSphere(.39,cq.Vector(-54.49,-32.,200.965),cq.Vector(0,0,1),-90,90,360)
    add('15 FMA head card illustrative drilled carrier','head',board)
    add('15 FMA015 force package and ball envelope','head',joint(body,ball))
    # Input pin bearing centered at X -54.49, including the spring eye.
    saddle=joint(box(-55.65,-36.23,201.355,2.45,8.46,.80),
                 box(-55.65,-36.23,195.62,2.45,.48,6.13),
                 box(-55.65,-28.25,195.62,2.45,.48,6.13),
                 box(-55.65,-35.90,195.50,.78,7.8,.82),
                 cyl(-55.65,-32.,196.,.875,2.36),
                 cyl(-53.39,-32.,196.,1.28,.37))
    # Rear stops on moving saddle couple to a positive lower stop even
    # after complete sensing package removal; nominal gap .155.
    saddle=joint(saddle,box(-55.6,-37.20,196.855,2.3,1.52,.65),
                 box(-55.6,-28.27,196.855,2.3,1.57,.65))
    add('15 floating reaction saddle and spring shoulder pin','head',saddle)
    for sign,g in [(-1,'near'),(1,'far')]:
        y=-32+sign*14.3
        for name,x0,y0 in [('GRIP',-58.,y),('OPEN',-52.,y+sign*2.0)]:
            # The supported fork underside and target surface are independent
            # of the commanded servo; the original steel yoke passes below.
            pkg=box(x0-1.25,y0-1.0,163.25,2.50,2.0,.80)
            card=box(x0-2.10,y0-1.70,164.06,4.2,3.4,.60)
            add('16 '+g+' '+name+' VCNT2020 envelope','head',pkg)
            add('16 '+g+' '+name+' detector card','head',card)
    # Each arm has a wide fixed outboard support and four card seating pads.
    for sign,g in [(-1,'near'),(1,'far')]:
        y=-32+sign*14.3
        lo=min(y,y+2*sign)-1.
        support=joint(box(-60.2,lo-1.10,164.67,10.45,6.20,1.05),
                    box(-61.7,min(-32.,lo),164.67,1.65,abs(-32.-lo)+.9,1.05),
                    box(-61.7,lo-1.10,164.67,2.0,2.50,1.05))
        add('16 '+g+' optical bridge brazed to main foot','head',support)
