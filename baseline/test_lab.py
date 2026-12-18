import unittest
from lab import run_one,getjson,SPEC
from judge import judge
from first_check import verify
from runner import run,cases,assess
from calendar_check import check

class LabTests(unittest.TestCase):
    def test_v1_freeze(self):
        verify()
    def test_ref(self):
        for group,k,expected,_ in cases():
            if group=='dev':
                with self.subTest(k=k):
                    self.assertEqual(run_one(k)['judgment']['temporal'],expected)
    def test_unknown(self):
        trial=run_one('base')['events']
        self.assertEqual(judge([x for x in trial if x['step']!='poll2'],SPEC)['temporal'],'UNKNOWN')
    def test_budget(self):
        self.assertEqual(run('deadline')['v2'],'PASS')
        self.assertEqual(run('missing_evidence')['v2'],'UNKNOWN')
    def test_repaired(self):
        for group,k,expected,_ in cases():
            with self.subTest(k=k):self.assertEqual(run(k)['v2'],expected)
    def test_missing_read(self):
        trial=run('base')['events']
        self.assertEqual(assess([x for x in trial if x['step']!='b_read'])['v2'],'UNKNOWN')
    def test_probe_replay(self):
        for probe in getjson('first_choice.json')['observations']:
            self.assertEqual(run_one(probe['case'],probe)['reached'],probe['case'] in {'base','shuffle'})
    def test_calendar(self):
        self.assertEqual(check('2025-07-10 18:00','20250710T180000Z',-4)['delta_minutes'],-240)
        self.assertEqual(check('2025-07-10 18:00','20250710T220000Z',-4)['result'],'PASS')
        self.assertEqual(check('2025-07-10 18:00','20250710T180000Z')['result'],'UNKNOWN')
if __name__=='__main__':unittest.main()
