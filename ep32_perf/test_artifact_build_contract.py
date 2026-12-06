import json,pathlib,copy,unittest
from artifact_build_contract import validate_artifact,validate_idle,REV,WHEEL,SUMMARY,CASE,CHECKS
A=json.loads(pathlib.Path(__file__).with_name('resources').joinpath('c939-bs64-v3-artifact-audit.json').read_text())
B=dict(revision=REV,native_revision=REV,wheel_sha256=WHEEL,reference_profile_enabled=False)
I=dict(idle=True,indeterminate=False,devices=[dict(device=i,state='idle',pids=[]) for i in range(16)])
class Gate(unittest.TestCase):
 def test_actual_saved_artifact(self):validate_artifact(A,B,REV,WHEEL,SUMMARY,CASE);validate_idle(I)
 def test_missing_each_check(self):
  for k in CHECKS:
   with self.subTest(k=k):
    a=copy.deepcopy(A);del a['artifact_checks'][k]
    with self.assertRaises(AssertionError):validate_artifact(a,B,REV,WHEEL,SUMMARY,CASE)
 def test_failed_each_check(self):
  for k in CHECKS:
   a=copy.deepcopy(A);a['artifact_checks'][k]=False
   with self.assertRaises(AssertionError):validate_artifact(a,B,REV,WHEEL,SUMMARY,CASE)
 def test_wrong_hashes(self):
  for values in [(REV,'bad',SUMMARY,CASE),(REV,WHEEL,'bad',CASE),(REV,WHEEL,SUMMARY,'bad')]:
   with self.assertRaises(AssertionError):validate_artifact(A,B,*values)
 def test_wrong_source(self):
  with self.assertRaises(AssertionError):validate_artifact(A,B,'00c',WHEEL,SUMMARY,CASE)
 def test_missing_data(self):
  a=copy.deepcopy(A);a['missing']=['file']
  with self.assertRaises(AssertionError):validate_artifact(a,B,REV,WHEEL,SUMMARY,CASE)
 def test_fake_wrapper_pass(self):
  a=copy.deepcopy(A);a['wrapper_status']='PASS'
  with self.assertRaises(AssertionError):validate_artifact(a,B,REV,WHEEL,SUMMARY,CASE)
 def test_current_busy(self):
  i=copy.deepcopy(I);i['devices'][4].update(state='busy',pids=[123])
  with self.assertRaises(AssertionError):validate_idle(i)
 def test_unknown(self):
  i=copy.deepcopy(I);i['indeterminate']=True
  with self.assertRaises(AssertionError):validate_idle(i)
if __name__=='__main__':unittest.main()
