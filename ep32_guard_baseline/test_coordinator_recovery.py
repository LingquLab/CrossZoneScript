import pathlib,tempfile,types,unittest,json,queue
from unittest.mock import patch
import coordinator_recovery as c
class Clock:
 def __init__(self):self.t=0
 def monotonic(self):self.t+=.01;return self.t
 def sleep(self,t):self.t+=t
class Scenario:
 def __init__(self,mode):self.mode=mode;self.calls=[]
 def peer(self,pre,host,agent_path,config,archive,inbox):
  owner=self
  class P:
   def __init__(self):
    self.host=host;self.stderr=types.SimpleNamespace(close=lambda:None);self.process=types.SimpleNamespace(wait=lambda **kw:0);self.done=False
    inbox.put((host,{'event':'ready'}))
   def send(self,command):
    owner.calls.append((host,command['action']))
    if command['action']=='arm':
     if host=='83' and owner.mode=='loss':inbox.put((host,{'event':'snapshot','available':False,'reason':'foreign_device_process'}))
     inbox.put((host,{'event':'armed'}))
    if command['action']=='launch':
     if owner.mode=='intent_rejected':self.finish(False)
     else:inbox.put((host,{'event':'started'}));self.finish(True)
    if command['action']=='stop':self.finish(False)
    return True
   def finish(self,launched):
    if self.done:return
    self.done=True;inbox.put((host,{'event':'finished','result':{'status':'EXITED' if launched else 'INTERRUPTED_REJECT_SAMPLES','launcher_started':launched,'exit_code':0 if launched else None,'samples_acceptable':launched,'cleanup_confirmed':True if launched else None}}))
   def close_control(self):pass
  return P()
class CoordinatorTests(unittest.TestCase):
 def scenario(self,mode):
  scenario=Scenario(mode);clock=Clock();hosts=['83','86']
  class InstantQueue(queue.Queue):
   def get(self,timeout=None):
    try:return self.get_nowait()
    except queue.Empty:clock.t+=31;raise
   def get_nowait(self):return queue.Queue.get(self,block=False)
  fakequeue=types.SimpleNamespace(Queue=InstantQueue,Empty=queue.Empty)
  with tempfile.TemporaryDirectory() as d,patch.object(c,'Peer',scenario.peer),patch.object(c,'time',clock),patch.object(c,'queue',fakequeue):
   result=c.run_attempt([],hosts,{h:'/private/guard_entry.py' for h in hosts},{h:{} for h in hosts},pathlib.Path(d)/'case',timeout=100)
  return result,scenario.calls
 def test_ready_then_resource_loss_revokes_and_no_launch_sent(self):
  r,calls=self.scenario('loss');self.assertEqual(r['status'],'NOT_LAUNCHED_WAIT');self.assertFalse(r['launch_released']);self.assertEqual(r['started_hosts'],[]);self.assertFalse(any(a=='launch' for _,a in calls))
 def test_launch_intent_rejected_is_not_claimed_started(self):
  r,_=self.scenario('intent_rejected');self.assertTrue(r['launch_released']);self.assertEqual(r['started_hosts'],[]);self.assertTrue(r['guard_confirmed_no_start']);self.assertEqual(r['status'],'NOT_LAUNCHED_WAIT')
 def test_real_started_event_required(self):
  r,_=self.scenario('success');self.assertEqual(r['status'],'PROCESS_EXECUTION_COMPLETE');self.assertEqual(r['started_hosts'],['83','86'])
 def test_no_positive_ledger_proof_prevents_retry(self):
  first={'status':'NOT_LAUNCHED_WAIT','launch_released':True,'started_hosts':[]}
  with tempfile.TemporaryDirectory() as d,patch.object(c,'run_attempt',return_value=first) as run:
   r=c._wait_then_run_locked([],['83','86'],{}, {'83':{'evidence_root':'/x'},'86':{'evidence_root':'/y'}},pathlib.Path(d),1800,lambda *_:False)
  self.assertEqual(run.call_count,1);self.assertEqual(r['status'],'NO_START_REQUIRES_LEDGER_AUDIT')
 def test_positive_proof_allows_wait_then_exactly_one_real_launch(self):
  first={'status':'NOT_LAUNCHED_WAIT','launch_released':True,'started_hosts':[]};second={'status':'PROCESS_EXECUTION_COMPLETE','launch_released':True,'started_hosts':['83','86']};proof=[]
  def verify(*args):proof.append(True);return True
  outcomes=iter([first,second])
  def attempt(*args,**kwargs):args[4].mkdir(parents=True);return next(outcomes)
  with tempfile.TemporaryDirectory() as d,patch.object(c,'run_attempt',side_effect=attempt) as run,patch.object(c,'time',Clock()):
   r=c._wait_then_run_locked([],['83','86'],{}, {'83':{'evidence_root':'/x'},'86':{'evidence_root':'/y'}},pathlib.Path(d),1800,verify)
  self.assertEqual(run.call_count,2);self.assertEqual(len(proof),1);self.assertEqual(r['status'],'PROCESS_EXECUTION_COMPLETE')
