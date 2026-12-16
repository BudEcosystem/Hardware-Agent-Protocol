"""Run the dual-feed circuit fixture and verify settled operating states."""
from pathlib import Path
import argparse, hashlib, json, subprocess, tempfile
import numpy as np

BASE=Path(__file__).resolve().parent
def run(binary):
    circuit=BASE/'supply.cir'
    with tempfile.TemporaryDirectory() as tmp:
        result=subprocess.run([binary,'-b',str(circuit)],cwd=tmp,capture_output=True,text=True,check=True)
        trace=np.loadtxt(Path(tmp)/'trace.dat',skiprows=1)
    assert trace[-1,0] >= .215-1e-8, result.stderr
    states={}
    for name,ms,hk,bus,vm in [
        ('idle HK only',15,True,True,False),('motor returned with request low',34,True,True,False),
        ('both sources and permit',55,True,True,True),('motor cut with permit still high',69,True,True,False),
        ('extended torque-off',85,True,True,False),('motor returns with request low',95,True,True,False),
        ('new request',108,True,True,True),('HK brownout with permit high',119,False,False,False),
        ('HK restored request low',136,True,True,False),('new request after HK restoration',146,True,True,True),
        ('primary 3V3 lost with permit high',153,True,True,False),('both inputs off',188,False,False,False),
        ('both 12 V inputs reversed',205,False,False,False)]:
        row=trace[np.argmin(abs(trace[:,0]-ms/1000))]
        assert (row[8]>11.7 if hk else row[8]<.10) and (row[7]>3.2 if bus else row[7]<.05) and (row[11]>11.7 if vm else row[11]<.01),(name,row)
        assert bool(row[10]>.5)==vm
        if 'reversed' in name:assert min(row[13],row[14])>-.01 and max(row[13],row[14])<.01
        states[name]={'t_ms':ms,'LOG12_V':round(row[8],4),'field_bus_V':round(row[7],4),'U7_SHDN_V':round(row[9],4),'coil_en':round(row[10],1),'VM_V':round(row[11],4)}
    keep=trace[(trace[:,0]>=.068)&(trace[:,0]<=.091)]
    assert keep[:,8].min()>11.9 and keep[:,7].min()>3.2 and keep[:,11].max()<.01
    return {'circuit_sha256':hashlib.sha256(circuit.read_bytes()).hexdigest(),'engine_version':subprocess.check_output([binary,'--version'],text=True).split('ngspice-')[1].split()[0],
            'continuous_torque_off_window_ms':[68,91],'minimum_LOG12_in_window_V':round(keep[:,8].min(),4),'states':states,
            'scope':'Topology fixture. Converters use idealized independent regulated outputs with an illustrative deep-brownout knee. Contacts are instantaneous. Board latency, UART integrity, temperature, hysteresis, source energy and coil/backfeed behavior require hardware characterization.'}
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--ngspice',default='ngspice');p.add_argument('--save',action='store_true');a=p.parse_args()
    results=run(a.ngspice);body=json.dumps(results,indent=2)+'\n'
    if a.save:(BASE/'review'/'supply.json').write_text(body)
    print(body)
