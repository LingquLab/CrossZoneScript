import unittest,json,pathlib,copy
from artifact_release_policy import admit_noprof,split_release,SUMMARY,CASE
A=json.loads(pathlib.Path(__file__).with_name('resources').joinpath('02b-bs32-noprof-audit.json').read_text())
class Policy(unittest.TestCase):
 def test_actual_remote_acceptance_precedes_postoccupancy(self):
  text=pathlib.Path(__file__).with_name('core16x40_perf_remote.py').read_text()
  self.assertLess(text.index("assert all(v==[100,100]"),text.index("run['test_artifact_acceptance']="))
  self.assertLess(text.index("run['test_artifact_acceptance']="),text.index('post_probe=subprocess.run'))
  self.assertNotIn("save();idle('post-idle')",text)
 def test_actual_postbusy_saved_success(self):
  admit_noprof(A,SUMMARY,CASE)
  s=split_release(True,dict(status='busy',safe_to_use=False,summary={'idle':10}))
  self.assertEqual(s['overall'],'STOPPED');self.assertEqual(s['test_artifact_acceptance'],'PASS');self.assertTrue(s['may_continue']);self.assertIsNone(s['post_idle'])
 def test_exit_nonzero(self):
  a=copy.deepcopy(A);a['process_exit']=1
  with self.assertRaises(AssertionError):admit_noprof(a,SUMMARY,CASE)
 def test_missing_each_check(self):
  for k in A['checks']:
   a=copy.deepcopy(A);del a['checks'][k]
   with self.assertRaises(AssertionError):admit_noprof(a,SUMMARY,CASE)
 def test_clock_failure(self):
  a=copy.deepcopy(A);a['checks']['original_clockgraph']=False
  with self.assertRaises(AssertionError):admit_noprof(a,SUMMARY,CASE)
 def test_bad_hash(self):
  for s,c in [('bad',CASE),(SUMMARY,'bad')]:
   with self.assertRaises(AssertionError):admit_noprof(A,s,c)
 def test_missing_file(self):
  a=copy.deepcopy(A);a['missing']=['summary']
  with self.assertRaises(AssertionError):admit_noprof(a,SUMMARY,CASE)
 def test_artifact_failure_never_bypassed(self):
  for idle in [True,False]:self.assertFalse(split_release(False,dict(status='idle' if idle else 'busy',safe_to_use=idle,summary={'idle':16 if idle else 10}))['may_continue'])
 def test_independent_release(self):self.assertEqual(split_release(True,dict(status='idle',safe_to_use=True,summary={'idle':16}))['overall'],'PASS')
if __name__=='__main__':unittest.main()
