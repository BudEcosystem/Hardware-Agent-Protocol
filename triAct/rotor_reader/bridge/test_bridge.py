from pathlib import Path
import json
import subprocess
import tempfile
import unittest


class Registers(unittest.TestCase):
    def test_bridge(self):
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory)/'state'
            proc=subprocess.Popen([str(Path(__file__).parent/'build/rotor-bridge-native'),'--state',str(state),
                                   '--reader-uid','00000000000000ca','--head-uid','0004a31234bd'],
                                  stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
            try:
                def read(n,line):
                    state.write_text(line)
                    print(f'RR1 {n:032x}',file=proc.stdin,flush=True)
                    return json.loads(proc.stdout.readline())
                a=read(1,'4094 1790 39 39')
                self.assertEqual(a['reader_uid'],'00000000000000ca')
                self.assertEqual(a['head_uid'],'0004a31234bd')
                self.assertEqual(a['evidence'],'fixture')
                self.assertEqual([s['raw'] for s in a['samples']],[4094,1790]*3)
                self.assertGreaterEqual(a['samples'][4]['at_us']-a['samples'][0]['at_us'],10000)
                self.assertEqual(read(1,'0 0 39 39')['error']['code'],'replayed-challenge')
                self.assertEqual([s['raw'] for s in read(2,'4094 1790 39 39 2')['samples']],
                                 [4094,1790,0,1792,2,1794])
                for n,(line,code) in enumerate([('-1 0 39 39','sensor-io'),('1 2 55 39','magnet-status'),
                     ('1 2 39 103','magnet-status'),('0 0 32 39','magnet-status'),
                     ('0 0 39 39 0 8192','sampling-mode'),('1 2 39 39 0 0 1','head-changed'),
                     ('1 2 39 39 0 0 2','head-identity')],start=3):
                    reply=read(n,line)
                    self.assertEqual(reply['error']['code'],code)
                    self.assertNotIn('samples',reply)
                self.assertEqual(read(10,'1 2 39 39')['sequence'],10)
            finally:
                proc.stdin.close(); proc.stdout.close(); proc.wait(timeout=1)
