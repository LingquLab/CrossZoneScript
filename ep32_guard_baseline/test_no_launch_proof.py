"""Fixtures only, no device query or remote execution."""
import pathlib,tempfile,json,unittest,io,contextlib
SOURCE=pathlib.Path(__file__).with_name('prove_no_launch_remote.py').read_text()
class NoLaunchTests(unittest.TestCase):
 def check_fixture(self,mutation=None):
  with tempfile.TemporaryDirectory() as d:
   d=pathlib.Path(d);root=d/'run';root.mkdir();(root/'jit-cache').mkdir();proc=d/'proc';proc.mkdir()
   (root/'launcher-cpu-identity.json').write_text('{}')
   (root/'sampler-summary.json').write_text(json.dumps({'worker_count':0}))
   g=root/'guard-a';g.mkdir();(g/'guard-result.json').write_text(json.dumps({'launcher_started':False,'status':'INTERRUPTED_REJECT_SAMPLES'}))
   observation={'pid':17,'classification':'foreign','reason':'NO_ACTIVE_OWNER','identity':{'pid':17,'start_ticks':9,'state':'S'},'started_utc':'fixture'}
   event={'event':'snapshot','result':{'cards':[{'card':12,'foreign_pids':[17],'identity_observations':[observation]}]}}
   (g/'guard-events.jsonl').write_text(json.dumps(event)+'\n')
   if mutation:mutation(root,g)
   source=SOURCE.replace("pathlib.Path('/proc').iterdir()","pathlib.Path("+repr(str(proc))+").iterdir()")
   with contextlib.redirect_stdout(io.StringIO()) as output:exec(compile(source,'proof-fixture','exec'),{'ROOT':str(root)})
   return json.loads(output.getvalue())
 def test_no_launch_and_live_no_owner_observation_retained(self):
  r=self.check_fixture();self.assertTrue(r['no_launch_proved']);self.assertEqual(r['foreign_identity_observations'][0]['identity_observations'][0]['reason'],'NO_ACTIVE_OWNER')
 def test_ledger_blocks(self):
  with self.assertRaises(AssertionError):self.check_fixture(lambda r,g:(r/'launch-once.json').write_text('{}'))
 def test_owned_session_blocks(self):
  with self.assertRaises(AssertionError):self.check_fixture(lambda r,g:(g/'owned-session.json').write_text('{}'))
 def test_cache_use_blocks(self):
  with self.assertRaises(AssertionError):self.check_fixture(lambda r,g:(r/'jit-cache/kernel').write_text('used'))
 def test_observed_worker_blocks(self):
  with self.assertRaises(AssertionError):self.check_fixture(lambda r,g:(r/'sampler-summary.json').write_text('{"worker_count":1}'))
 def test_started_event_blocks(self):
  with self.assertRaises(AssertionError):self.check_fixture(lambda r,g:(g/'guard-events.jsonl').write_text('{"event":"started"}\n'))
