from pathlib import Path
import json,tempfile,sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from verify_runs import compare,GOLD
class Compare(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.p=Path(t.name)/'temp.jsonl'
        self.rows=[json.loads(line) for line in GOLD.read_text(encoding='utf8').splitlines()]
    def verify(self):
        self.p.write_text(''.join(json.dumps(r)+'\n' for r in self.rows),encoding='utf8')
        return compare(self.p,'http')
    def test_same(self):
        self.assertEqual(self.verify()['n_differences'],0)
    def test_not_browser(self):
        self.verify()
        with self.assertRaises(ValueError):compare(self.p,'browser')
    def test_missing(self):
        self.rows.pop()
        with self.assertRaises(ValueError):self.verify()
    def test_duplicate(self):
        self.rows[-1]=self.rows[0]
        with self.assertRaises(ValueError):self.verify()
    def test_enabled(self):
        self.rows[0]['events'][0]['enabled']=[]
        self.assertGreater(self.verify()['n_differences'],0)
    def test_missing_evidence(self):
        self.rows[0]['events'].pop()
        self.assertGreater(self.verify()['n_differences'],0)
    def test_label_only(self):
        self.rows[0]['verdict']='ERROR'
        self.assertGreater(self.verify()['n_differences'],0)
if __name__=='__main__':unittest.main()
