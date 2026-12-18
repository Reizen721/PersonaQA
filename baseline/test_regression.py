import unittest
import regression as impl
class Controls(unittest.TestCase):
    def test_disabled(self):
        self.assertEqual(impl.replay('locked_receipts')['verdict'],'PASS')
        self.assertEqual(impl.replay('repeat_take')['verdict'],'FAIL')
    def test_holders(self):
        self.assertEqual(impl.replay('batch_release')['verdict'],'PASS')
        self.assertEqual(impl.replay('brief_other_hold')['verdict'],'FAIL')
    def test_no_proof(self):
        ev=impl.replay('base')['events']
        ev[-1].pop('enabled')
        self.assertEqual(impl.check(ev)[0],'UNKNOWN')
if __name__=='__main__':unittest.main()
