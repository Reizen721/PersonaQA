"""Fixture transport checks only. Temporary dummy responses never enter real observations."""
import unittest,subprocess,sys,tempfile,csv
from pathlib import Path
from urllib.request import build_opener,ProxyHandler
from collections import Counter
from user_pilot import allocation
class Pilot(unittest.TestCase):
    def test_balance(self):
        self.assertEqual(sorted(Counter(allocation()).values()),[6]*4)
    def test_http(self):
        for withdraw in (True,False):
            with tempfile.TemporaryDirectory() as d:
                cmd=[sys.executable,'-B',str(Path(__file__).with_name('user_pilot.py')),'1','--port','0','--out',d]
                with subprocess.Popen(cmd,stdout=subprocess.PIPE,text=True) as proc:
                    try:
                        url=proc.stdout.readline().strip()
                        op=build_opener(ProxyHandler({}))
                        def call(path,data=None):
                            with op.open(url+path,data=data,timeout=2) as r:return r.read().decode()
                        self.assertIn('同意',call(''))
                        self.assertIn('个人中心',call('begin',b''))
                        if withdraw:
                            self.assertIn('已退出',call('withdraw',b''))
                            self.assertEqual(list(Path(d).iterdir()),[])
                        else:
                            self.assertIn('待确认',call('service'))
                            self.assertIn('已报名',call('take',b''))
                            self.assertIn('试测完成',call('finish',b''))
                            with (Path(d)/'P01.csv').open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
                            self.assertEqual(rows[-1]['claimed'],'1')
                        self.assertEqual(proc.wait(timeout=2),0)
                    finally:
                        if proc.poll() is None:proc.terminate()
if __name__=='__main__':unittest.main()
