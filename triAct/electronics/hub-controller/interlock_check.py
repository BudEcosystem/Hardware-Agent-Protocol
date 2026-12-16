"""Bench-model check of the carrier's two RC windows and asynchronously cleared latches."""
import argparse
import itertools
import json
import subprocess
import tempfile
from pathlib import Path

# Hardware pin order in the normally closed limit harness and the 44-way PCB.
NETS = ('DATUM_SEND', 'DATUM_RETURN', 'CEILING_SEND', 'CEILING_RETURN')
CIRCUIT = """TriAct carrier actual sense circuits
V5 v5 0 5
Rref1 v5 upper 10k
Rref2 upper lower 10k
Rref3 lower 0 10k
Vnc cmd1 0 PWL(0 1 39.999m 1 40m 0 59.999m 0 60m 1)
Vshort cmd2 0 PWL(0 0 99.999m 0 100m 1 119.999m 1 120m 0)
Rpull1 v5 datum 2.2k
Rpull2 v5 ceiling 2.2k
Rload1 datum eol1 2.2k
Sdatum eol1 ret1 cmd1 0 sw
Rload2 ceiling ret2 2.2k
Sshort ceiling ret2 cmd2 0 sw
Rret1 ret1 0 10
Rret2 ret2 0 10
Cf1 datum 0 220n
Cf2 ceiling 0 220n
Rat1 datum a1 100k
Rab1 a1 0 100k
Rat2 ceiling a2 100k
Rab2 a2 0 100k
Ca1 a1 0 10n
Ca2 a2 0 10n
.model sw SW(Ron=0.05 Roff=1e12 Vt=0.5 Vh=0)
.control
tran 0.025m 260m
set wr_vecnames
set wr_singlescale
wrdata {path} v(datum) v(ceiling) v(lower) v(upper)
quit
.endc
.end
"""


def gates(global_latch, focus_latch, requested, loader_requested):
    return [bool(bit and (focus_latch if i < 2 else global_latch))
            for i, bit in enumerate(requested)] + [bool(loader_requested and global_latch)]


def run(executable):
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / 'voltages.txt'
        source = Path(tmp) / 'focus.cir'
        source.write_text(CIRCUIT.format(path=output))
        subprocess.run([executable, '-b', str(source)], capture_output=True, check=True)
        rows = [list(map(float, row.split())) for row in output.read_text().splitlines()[1:]]
    glob = focus = arm_prior = False
    timeline = []
    for time, datum, ceiling, lower, upper in rows:
        ms = time * 1000
        stop_ok = not 140 <= ms < 155
        watchdog_ok = not 210 <= ms < 225
        vin_ok = ms >= 10 and not 247 <= ms < 254
        arm = any(a <= ms < z for a, z in ((20,28), (80,88), (145,172), (188,196), (232,239)))
        windows = lower < datum < upper, lower < ceiling < upper
        global_clear_released = stop_ok and watchdog_ok and vin_ok
        focus_clear_released = global_clear_released and all(windows)
        if not global_clear_released:
            glob = False
        elif arm and not arm_prior:
            glob = True
        if not focus_clear_released:
            focus = False
        elif arm and not arm_prior:
            focus = True
        arm_prior = arm
        timeline.append((ms, datum, ceiling, windows, glob, focus))
    outcomes = {}
    for key, ms, goal in [
        ('power_up_disarmed',15,(False,False)),('first_physical_arm',23,(True,True)),
        ('datum_open_only_focus_drops',43,(True,False)),('datum_reclosed_no_restart',65,(True,False)),
        ('second_physical_arm',83,(True,True)),('ceiling_wire_short',103,(True,False)),
        ('ceiling_restored_no_restart',127,(True,False)),('global_stop',142,(False,False)),
        ('held_arm_through_stop_release',165,(False,False)),('fresh_physical_arm',191,(True,True)),
        ('watchdog_trip',216,(False,False)),('heartbeat_returns',227,(False,False)),
        ('physical_rearm_after_watchdog',235,(True,True)),('supply_undervoltage',250,(False,False)),
        ('supply_recovers_no_restart',257,(False,False))]:
        actual = min(timeline, key=lambda t: abs(t[0]-ms))
        assert tuple(actual[4:]) == goal, (key, actual)
        outcomes[key] = {'sample_ms': ms, 'global_q':actual[4], 'focus_q':actual[5],
                         'datum_V':round(actual[1],4),'ceiling_V':round(actual[2],4)}
    tested = 0
    for glob,focus,loader in itertools.product((False,True), repeat=3):
        if focus and not glob:
            continue
        for req in itertools.product((False,True),repeat=8):
            y=gates(glob,focus,req,loader)
            assert all((not enabled) or (requested and (focus if i<2 else glob))
                       for i,(enabled,requested) in enumerate(zip(y[:8],req)))
            assert y[8] == (glob and loader)
            tested += 1
    edges = [next(row[0] for row in timeline if row[0] >= inst and not row[3][side]) - inst
             for inst, side in [(40,0),(100,1)]]
    return {'method':'ngspice RC circuit sampling and Boolean D-flop model; nominal parts',
            'request_and_permit_combinations':tested,'analog_window_crossings_ms':
                {'datum_open':round(edges[0],4),'ceiling_short':round(edges[1],4)},
            'cases':outcomes}


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ngspice',default='ngspice')
    print(json.dumps(run(parser.parse_args().ngspice),indent=2))
