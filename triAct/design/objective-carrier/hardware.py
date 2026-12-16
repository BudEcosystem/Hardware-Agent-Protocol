"""Generate separable board, connector and cable meshes from the released PCB."""
import argparse,json,math
import numpy as np
import manifold3d as mf
from case import box,cyl,rr,hexagon
from layout import P,data,xyz,interfaces
M=mf.Manifold
PACK={};META={}
def add(n,o,material,g):
    if o.status()!=mf.Error.NoError or o.is_empty():raise RuntimeError(n)
    key=str(len(META));m=o.to_mesh64()
    PACK[key+'v']=np.array(m.vert_properties[:,:3],dtype=np.float32);PACK[key+'f']=np.array(m.tri_verts,dtype=np.int32)
    META[key]=dict(name=n,mat=material,group=g)
def join(solids):return M.batch_boolean(solids,mf.OpType.Add)
def tube(x,y,a,b,ro,ri):
    return cyl(x,y,a,b,ro)-cyl(x,y,a-.05,b+.05,ri)
def screw(x,y,tip,bearing,diam,headr,headheight,hexw):
    body=cyl(x,y,tip,bearing,diam/2)+cyl(x,y,bearing,bearing+headheight,headr)
    return body-hexagon(x,y,bearing+headheight*.36,bearing+headheight+.1,hexw)
def section_xz(x,y,z,poly,length):
    # Path extrudes along +Y with the outer footprint in the X-Z plane.
    pts=np.asarray(poly)*[1,-1]
    return mf.CrossSection([pts[::-1]]).extrude(length).rotate((-90,0,0)).translate((x,y,z))
def perimeter(x,y,w,d,z,h,r=.4):return rr(x-w/2,y-d/2,x+w/2,y+d/2,r,z,z+h)
def parts():
    holes=[];plating=[];pads=[]
    outline=np.asarray([xyz(u,v)[:2] for u,v in data['outline']])
    board=mf.CrossSection([outline]).extrude(1.6).translate((0,0,175.4))
    if board.is_empty():board=mf.CrossSection([outline[::-1]]).extrude(1.6).translate((0,0,175.4))
    for ref,d in data['parts'].items():
        for a in d['pads']:
            x,y,_=xyz(a['x'],a['y']);dr=a['drill']
            if dr:
                holes.append(cyl(x,y,175.,177.3,dr/2))
                if ref[0]!='H':plating.append(tube(x,y,177.,177.033,dr/2+.29,dr/2))
            elif ref[0] in 'RQC':
                pads.append(box((x-.44,y-.49,177.),(x+.44,y+.49,177.032)))
    add('80 × 64 routed acquisition PCB',board-join(holes),'board','main')
    add('PTH annuli and surface lands',join(plating+pads),'tin','lands')
    for ref,d in sorted(data['parts'].items()):
        x,y,_=xyz(*d['datum']);rot=d['rotation_deg']
        if ref[0] in 'RC':
            L,W=(2.,1.25) if int(rot)%180==0 else (1.25,2.)
            add(ref+' | '+d['value'],box((x-L/2,y-W/2,177.034),(x+L/2,y+W/2,177.65 if ref[0]=='R' else 178.1)),'ic' if ref[0]=='R' else 'tan','passives')
        if ref[0]=='Q':
            add(ref+' | AO3400A',perimeter(x,y,1.60 if rot%180==0 else 2.9,2.90 if rot%180==0 else 1.60,177.06,.98,.16),'ic','passives')
        if ref[0]=='H':
            low=165.; add(ref+' | M2.5 plated steel fixing',screw(x,y,165.,177.,2.5,2.25,2.2,2.),'metal','board fix')
            add(ref+' | captive M2.5 hex nut',hexagon(x,y,165.1,167.1,5.)-cyl(x,y,164.,168.,1.29),'metal','board fix')
    # Native DIP footprint fixes every solder leg. Body dimensions bound Microchip 300 mil PDIP.
    a=data['parts']['U2'];p=np.array([xyz(q['x'],q['y']) for q in a['pads']]);x,y,_=p.mean(0)
    add('U2 | MCP3008 PDIP',perimeter(x,y,6.35,19.3,177.38,3.5,.55),'ic','ADC')
    leads=[]
    for px,py,_ in p:
        sx=1 if px<x else -1
        leads.append(box((px-.22,py-.23,174.05),(px+.22,py+.23,178.45)))
        leads.append(box((min(px,px+sx*1.),py-.22,178.15),(max(px,px+sx*1.),py+.22,178.55)))
    add('U2 | sixteen formed leads',join(leads),'tin','ADC')
    for ref,con in interfaces()['headers'].items():
        contacts=con['contacts'];x=222.;y=contacts[0]['xyz'][1];g=ref+' fixed';gm=ref+' removable'
        hdr=perimeter(x,y+.55,9.9,4.5,177.,6.,.20)-perimeter(x,y+.55,8.75,3.44,177.95,5.3,.11)
        hdr-=box((x-3.15,y-2.1,180.55),(x+3.15,y-.75,183.3))
        add(ref+' | B4B-PH header',hdr,'cream',g)
        pins=[];term=[]
        plug=perimeter(x,y+.55,8.43,3.05,178.26,4.74,.19)+perimeter(x,y+.55,9.80,4.46,183.01,1.99,.22)
        plug+=box((x-3.,y-1.49,181.0),(x+3.,y-.79,183.55))
        for item in contacts:
            px,py,_=item['xyz']
            pins.append(box((px-.22,py-.22,173.60),(px+.22,py+.22,181.9)))
            plug-=box((px-.63,py-.57,178.0),(px+.63,py+.57,185.15))
            term.append(box((px-.51,py-.46,178.42),(px+.51,py+.46,183.8))-box((px-.29,py-.28,178.3),(px+.29,py+.28,183.95)))
        add(ref+' | four solder posts',join(pins),'tin',g)
        add(ref+' | PHR-4 housing',plug,'cream',gm)
        add(ref+' | four SPH contacts',join(term),'tin',gm)
    # 40 pin sockets, module header spacers and 6 mm insertion. Pad centres set by PCB.
    pico_group='Pico H removable';pads=data['parts']['U1']['pads'];pt=np.array([xyz(q['x'],q['y']) for q in pads])
    cx,cy,_=xyz(*data['parts']['U1']['datum'])
    for i,sx in enumerate(sorted(set(pt[:,0]))):
        row=pt[abs(pt[:,0]-sx)<.001];lo=row[:,1].min()-1.27;hi=row[:,1].max()+1.27
        s=box((sx-1.27,lo,177.),(sx+1.27,hi,185.51));pins=[];posts=[]
        spacer=box((sx-1.26,lo,185.51),(sx+1.26,hi,188.05))
        for px,py,_ in row:
            s-=box((px-.49,py-.49,178.70),(px+.49,py+.49,185.7))
            posts.append(box((px-.31,py-.31,174.36),(px+.31,py+.31,177.02)))
            pins.append(box((px-.32,py-.32,179.51),(px+.32,py+.32,189.52)))
        add('U1 | Samtec socket '+str(i+1),s,'ic','socket')
        add('U1 | socket tails '+str(i+1),join(posts),'tin','socket')
        add('Pico H | 20 pin spacer '+str(i+1),spacer,'ic',pico_group)
        add('Pico H | insertion pins '+str(i+1),join(pins),'metal',pico_group)
    pm=perimeter(cx,cy,21,51,188.05,1.,.75)
    for xx in [cx-5.7,cx+5.7]:
        for yy in [cy-23.5,cy+23.5]:pm-=cyl(xx,yy,187.,190.,1.05)
    for x,y,_ in pt:pm-=cyl(x,y,187.,190.,.51)
    add('Pico H | module circuit board',pm,'pico',pico_group)
    add('Pico H | RP2040',perimeter(cx,cy-1.,7.05,7.05,189.05,1.,.22),'ic',pico_group)
    add('Pico H | flash',perimeter(cx-4.2,cy+7.6,2.1,3.2,189.05,.85,.15),'ic',pico_group)
    add('Pico H | BOOTSEL',perimeter(cx+3.7,cy-12.5,3.2,3.2,189.05,1.8,.2),'cream',pico_group)
    add('Pico H | SWD socket',perimeter(cx,cy+20.9,10,4,189.05,4.4,.3),'cream',pico_group)
    # USB face at cy-25.75, full-size micro-B entry. Chamfered socket throat.
    usb_poly=[(-3.95,-1.55),(3.95,-1.55),(3.95,.64),(3.20,1.55),(-3.20,1.55),(-3.95,.64)]
    plug_poly=[(-3.38,-.88),(3.38,-.88),(3.38,.34),(2.83,.89),(-2.83,.89),(-3.38,.34)]
    cy_usb=cy-25.75;zc=190.60
    shell=section_xz(cx,cy_usb,zc,usb_poly,5.6)-section_xz(cx,cy_usb-.02,zc,np.array(plug_poly)*1.12,5.23)
    add('Pico H | Micro-B receptacle shell',shell,'metal',pico_group)
    add('Pico H | Micro-B tongue',box((cx-2.12,cy_usb+.55,zc-.35),(cx+2.12,cy_usb+5.28,zc-.07)),'ic',pico_group)
    for pin in range(5):
        x=cx+(pin-2)*.65
        add('Pico H | USB contact '+str(pin+1),box((x-.12,cy_usb+.9,zc-.071),(x+.12,cy_usb+4.40,zc-.02)),'gold',pico_group)
    # Represent both complete ends and buried clearance of the detachable host cable.
    pm=section_xz(cx,cy_usb-.45,zc,plug_poly,5.5)-box((cx-2.37,cy_usb-.50,zc-.54),(cx+2.37,cy_usb+5.2,zc+.27))
    add('USB | Micro-B male metal shell',pm,'metal','USB plug')
    add('USB | Micro-B 11 × 6.2 overmold',rr(cx-5.5,cy_usb-18.5,cx+5.5,cy_usb-.45,1.1,zc-3.1,zc+3.1),'rubber','USB plug')
    add('USB | Micro-B boot',M.cylinder(13.,1.75,3.1,circular_segments=40).rotate((-90,0,0)).translate((cx,cy_usb-31.5,zc)),'rubber','USB plug')
    # The cable length used by the drawn A-to-Micro-B assembly includes its two connector stacks.
    y0=cy_usb-31.5;zrest=166.10; Y= -75.; R=30.; X=334.
    pts=[(cx,y0,zc)]
    def line(a,b,n):
        for q in np.linspace(a,b,n+1)[1:]:pts.append(tuple(q))
    line([cx,y0,zc],[cx,Y,zc],40)
    for a in np.linspace(0,math.pi/2,70)[1:]:pts.append((cx+R*(1-math.cos(a)),Y-R*math.sin(a),zc))
    line(pts[-1],(X,Y-R,zc),55)
    for a in np.linspace(0,math.pi/2,70)[1:]:pts.append((X+R*math.sin(a),Y-R*math.cos(a),zc))
    line(pts[-1],(X+R,46,zc),165)
    p=np.array(pts);ss=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p,axis=0),axis=1))];t=np.clip((ss-22)/190,0,1);p[:,2]=zc+(zrest-zc)*t**3*(10-15*t+6*t*t)
    ss=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p,axis=0),axis=1))];sref=300.-(31.5+5.05)-40.0
    idx=np.searchsorted(ss,sref);p=np.vstack([p[:idx],p[idx-1]+(p[idx]-p[idx-1])*(sref-ss[idx-1])/(ss[idx]-ss[idx-1])])
    ux,uy,uz=p[-1];uz+=2.15  # Parked USB-A overmold sets the cord exit on its centre.
    # Rise the final straight smoothly so the USB-A shell/overmold rests on the roof.
    last=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p,axis=0),axis=1))];u=np.clip((last-last[-1]+35)/35,0,1);p[:,2]+=2.15*u**3*(10-15*u+6*u*u)
    add('USB | A boot',M.cylinder(9.,1.75,3.35,circular_segments=40).rotate((-90,0,0)).translate((ux,uy,uz)),'rubber','USB end')
    add('USB | A overmold',rr(ux-7.8,uy+9,ux+7.8,uy+28.,1.25,uz-4.25,uz+4.25),'rubber','USB end')
    add('USB | A shell',box((ux-6.,uy+28,uz-2.2),(ux+6.,uy+40,uz+2.2))-box((ux-5.64,uy+27.8,uz-1.83),(ux+5.64,uy+40.1,uz+1.83)),'metal','USB end')
    add('USB | A insulator',box((ux-5.25,uy+27.9,uz-.15),(ux+5.25,uy+39,uz+1.5)),'ic','USB end')
    for i in range(4):
        xx=ux+(i-1.5)*2.
        add('USB | A contact '+str(i+1),box((xx-.44,uy+30,uz-.23),(xx+.44,uy+38.5,uz-.15)),'gold','USB end')
    # Releasable thin strap passes both vertical tray apertures. Remove to service the host lead.
    outer=[(-4.15,-6.25),(4.15,-6.25),(4.15,-1.0),(2.12,1.82),(1.10,2.31),(-1.10,2.31),(-2.12,1.82),(-4.15,-1.0)]
    inner=[(-3.52,-5.58),(3.52,-5.58),(3.52,-1.05),(1.70,1.47),(.82,1.90),(-.82,1.90),(-1.70,1.47),(-3.52,-1.05)]
    tie=section_xz(cx,-64.15,zc,outer,2.5)-section_xz(cx,-64.17,zc,inner,2.54)
    add('USB | releasable 2.5 mm strain tie',tie,'rubber','USB restraint')
    for i,(x,y) in enumerate([(204.,-27.25),(291.5,45.8)],1):
        add('Lid | M2.5 × 10 fastener '+str(i),screw(x,y,191.85,201.85,2.50,2.25,2.5,2.),'metal','lid fix')
        add('Lid | M2.5 captured nut '+str(i),hexagon(x,y,193.73,195.73,5.)-cyl(x,y,192.,197.,1.29),'metal','lid nut')
    add('Hub | shared M3 × 12 screw',screw(200,41,155.80,167.80,3.,2.75,3.,2.5),'metal','hub anchor')
    return p
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=__import__('pathlib').Path);a=ap.parse_args();a.folder.mkdir(parents=True,exist_ok=True)
    p=parts();np.savez_compressed(a.folder/'hardware.npz',**PACK);(a.folder/'hardware.json').write_text(json.dumps(META));np.savetxt(a.folder/'usb.csv',p,delimiter=',')
