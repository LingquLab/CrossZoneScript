import ast,pathlib,unittest
SOURCE=pathlib.Path(__file__).with_name('host79_authorized_cleanup_remote.py').read_text()
fn=next(n for n in ast.parse(SOURCE).body if isinstance(n,ast.FunctionDef) and n.name=='compute')
ns=dict(pathlib=pathlib,protected={1,999});exec(compile(ast.Module(body=[fn],type_ignores=[]),'actual-cleanup-classifier','exec'),ns)
def process(exe,pid=1064667):return dict(pid=pid,exe=exe,argv=[exe,'-b','7172','-e','1G','-n','20'])
class Classifier(unittest.TestCase):
 def test_exact_fresh_evidence_executable(self):self.assertTrue(ns['compute'](process('/usr/local/Ascend/cann-9.2.T101/tools/hccl_test/bin/reduce_test')))
 def test_similar_name_other_location(self):self.assertFalse(ns['compute'](process('/tmp/reduce_test')))
 def test_sshd_protected(self):self.assertFalse(ns['compute'](process('/usr/sbin/sshd')))
 def test_hydra_not_assumed_respawning(self):self.assertFalse(ns['compute'](process('/usr/local/mpich-3.2.1/bin/hydra_pmi_proxy')))
 def test_current_ancestor_protected(self):self.assertFalse(ns['compute'](process('/usr/local/Ascend/cann-9.2.T101/tools/hccl_test/bin/reduce_test',999)))
 def test_missing_identity(self):self.assertFalse(ns['compute'](None))
if __name__=='__main__':unittest.main()
