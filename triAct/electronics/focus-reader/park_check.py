"""Check the five-volt switch load, 3V3 readback and static field faults in ngspice."""
import itertools
import subprocess
import tempfile
from pathlib import Path

def simulate(binary, folder, scenario, nc=True, no=False, forcing='', vdd=3.3, wet=6.5596):
    # The regulator boundary is the checked divider/ripple envelope; this is not a switching model.
    circuit=f"""Park contact challenge {scenario}
Vdd logic 0 {vdd}
Vwet boost 0 {wet}
Vcmd gp3 0 PULSE(0 {vdd} 600u 0.5u 0.5u 1200u 5m)
Rg gp3 en 100
Roff en 0 100k
Cng en 0 0.7n
Sq3 pg 0 en 0 NS
Rpg pg boost 10k
Cpg pg boost 0.7n
Sq2 boost fwd boost pg PS
.model NS SW(Ron=.068 Roff=1e12 Vt=1.3 Vh=.08)
.model PS SW(Ron=.085 Roff=1e12 Vt=1.4 Vh=.08)
D2 fwd lim SBD
.model SBD D(IS=22n N=1.08 RS=.18)
R9 lim com 680
R19 lim com 680
R20 com 0 100k
Rnc com nc {'.10' if nc else '1e12'}
Rno com no {'.10' if no else '1e12'}
R10 nc 0 3.3k
R11 no 0 3.3k
R12 nc gnc 10k
R13 no gno 10k
C4g gnc 0 1n
C5g gno 0 1n
Sq4 invnc 0 gnc 0 NS
Sq5 invno 0 gno 0 NS
R21 logic invnc 10k
R22 logic invno 10k
C3a invnc 0 10p
C3b invno 0 10p
Bbuf1 gp4 0 V=V(logic)*(1-tanh((V(invnc)-1.5)*8))/2
Bbuf2 gp5 0 V=V(logic)*(1-tanh((V(invno)-1.5)*8))/2
{forcing}
.tran 2u 2.8m
.control
set wr_singlescale
run
wrdata park.txt v(com) v(nc) v(no) v(gp4) v(gp5) v(lim) v(boost)
quit
.endc
.end
"""
    (folder/"park.cir").write_text(circuit)
    subprocess.run([binary,"-b","park.cir"],cwd=folder,capture_output=True,text=True,check=True)
    wave=[[float(f) for f in row.split()] for row in (folder/"park.txt").read_text().splitlines()]
    phases=[min(wave,key=lambda v:abs(v[0]-t)) for t in (.0005,.00110,.00230)]
    bits=[int(s[4]>2.)+2*int(s[5]>2.) for s in phases]
    c=phases[1]
    return {'scenario':scenario,'GP4_GP5_masks':bits,'decoded':{(0,1,0):'outside',(0,2,0):'inside'}.get(tuple(bits),'invalid'),
            'selected_COM_V':round(c[1],4),'contact_load_current_mA':[round(c[2]/3.3,4),round(c[3]/3.3,4)],
            'single_R680_dissipation_W':round((c[6]-c[1])**2/680,5),
            'GPIO_minmax_V':[round(min(min(s[4],s[5]) for s in wave),5),round(max(max(s[4],s[5]) for s in wave),5)]}

def audit(binary):
    rows=[]
    scenarios=[
        ('NC',(True,False),'','outside'),('NO',(False,True),'','inside'),
        ('both_open',(False,False),'','invalid'),('both_closed',(True,True),'','invalid'),
        ('COM_short_ground',(True,False),'Vfault com 0 0','invalid'),
        ('COM_forced_negative12',(True,False),'Vfault com 0 -12','invalid'),
        ('COM_forced_positive12',(True,False),'Vfault com 0 12','invalid'),
        ('unselected_NO_short_positive12',(True,False),'Vfault no 0 12','invalid'),
        ('selected_NC_short_ground',(True,False),'Vfault nc 0 0','invalid'),
        ('NC_NO_shorted',(True,False),'Rfault nc no .10','invalid')]
    with tempfile.TemporaryDirectory() as t:
        folder=Path(t)
        for name,state,forcing,expected in scenarios:
            r=simulate(binary,folder,name,*state,forcing)
            assert r['decoded']==expected,(r,expected)
            assert r['GPIO_minmax_V'][0]>=0 and r['GPIO_minmax_V'][1]<=3.3
            rows.append(r)
        unpowered=simulate(binary,folder,'USB_removed_NC_forced_positive12',False,False,'Vfault nc 0 12',vdd=0.,wet=0.)
        assert unpowered['GPIO_minmax_V']==[0,0];rows.append(unpowered)
    # 1% divider ratio, IC reference endpoints, +/-1uA FB error, +/-100mV extra rail
    # ripple/regulation assumption; use 0.50V max forward and explicitly include the COM bleed.
    regulated=[];selected=[];contact_ma=[];short_ma=[];worst_res=[]
    for vr,rt,rb,fb,ripple,drop,series,load,bleed in itertools.product(
        (1.208,1.258),(43200*.99,43200*1.01),(9900,10100),(-1e-6,1e-6),(-.1,.1),
        (.0,.50),(340*.99,340*1.01),(3300*.99,3300*1.01),(99000,101000)):
        voltage=vr*(1+rt/rb)+rt*fb+ripple
        equivalent=1/(1/load+1/bleed)
        output=(voltage-drop)*equivalent/(equivalent+series+.10)
        regulated.append(voltage);selected.append(output);contact_ma.append(1000*output/load);short_ma.append(voltage/series*1000)
        worst_res.append((voltage+12)**2/(680*.99))
    assert min(selected)>5 and min(contact_ma)>1
    return {'simulated':rows,'rail_V':[min(regulated),max(regulated)],'closed_contact_terminal_V':[min(selected),max(selected)],
            'selected_contact_current_mA':[min(contact_ma),max(contact_ma)],'COM_ground_short_max_mA':max(short_ma),
            'minus12V_short_max_each_1W_resistor_W':max(worst_res),
            'scope':'Field short calculations to ground and +/-12 V. Semiconductor gates and idealized Schmitt transfer in SPICE; rated gate withstand is +/-20 V, not an ESD test. Regulator control loop, dynamics, ripple, contact wetting, timing and physical bounce require measurement.'}
