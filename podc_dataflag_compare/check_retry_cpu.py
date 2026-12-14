"""No hardware: conflict retries, error precedence, resume and completed-kernel evidence."""
import ast,contextlib,copy,io,json,tempfile
from pathlib import Path
from unittest.mock import patch
import controller,retry_bastion
from failure_kind import classify


def rows(bs,branch="faststart"):
 return [dict(rank=r,branch=branch,bs=bs,mode='baseline',pass_=True,stage='complete',world=64,commit=retry_bastion.COMMITS[branch],source_modified=False,source_patch=None,fused_launch_requested=True,megamoe_kernel_completed=True,output_verified_after_measurement=True,correctness=dict(rounds=3,finite_output='PASS',repeated_output='PASS',mte_reference='PASS',expert_counts='PASS'),durations_us=[100+r+i for i in range(50)],clock_samples=[dict(reference_cycle=10000+i) for i in range(50)],verified_aligned_launches=106,max_measured_release_skew_us=.001,max_calibration_error_bound_us=2,alignment_rejections=[],rejected_alignment_count=0,total_fused_launches=106,calibration_retry_count=0) for r in range(64)]


def scenario(kernel_failure=False):
 with tempfile.TemporaryDirectory() as directory:
  root=Path(directory);(root/'deployment-state.json').write_text(json.dumps(dict(pass_=True,commits=retry_bastion.COMMITS)))
  calls=[];sleeps=[];current={}
  class Client:
   def __init__(self):self.returncode=125 if len(calls)==1 else 0
   def communicate(self,timeout):return ('','')
  def acquire(args):calls.append(args);current['bs']=int(args[1]);current['branch']=args[0];return [Client() for _ in range(8)],[{}]
  def collect(host,node,run):
   data=rows(current['bs'],current['branch'])[node*8:(node+1)*8];abort=None
   if len(calls)==1:
    for row in data:row.update(pass_=False,stage='init_dist',fused_launch_requested=False,megamoe_kernel_completed=False)
    if node==0:
     abort=dict(reason='unknown_occupancy_or_mapping',node='0')
     if kernel_failure:data[0].update(stage='correctness',fused_launch_requested=True,megamoe_kernel_completed=True,error_type='AssertionError',error='URMA/MTE reference mismatch')
   return dict(rows=data,log='worker.log',abort_request=abort)
  with patch.object(retry_bastion,'ROOT',root),patch.object(retry_bastion,'cleanup_evidence',return_value=[]),patch.object(controller,'acquire',acquire),patch.object(controller,'collect',collect),patch.object(controller,'occupancy',return_value=dict(summary=dict(idle=64,busy=0,unknown=0))),patch.object(retry_bastion.time,'sleep',side_effect=sleeps.append),contextlib.redirect_stdout(io.StringIO()) as capture:
   code=retry_bastion.main()
  state=json.loads(capture.getvalue())
  if kernel_failure:
   assert code==1 and state['stage']=='stopped_kernel_correctness_failure' and len(calls)==1 and not sleeps
   assert (root/'fault-manifest.json').is_file() and (root/(state['active_run']+'-records.json')).is_file()
  else:
   assert code==0 and state['stage']=='benchmark_complete'
   assert [(call[0],int(call[1])) for call in calls]==[retry_bastion.PLAN[0]]+retry_bastion.PLAN and sleeps==[30]
   assert [(case['branch'],case['bs']) for case in state['cases']]==retry_bastion.PLAN
   assert len(state['comparisons'])==3 and all(c['speedup']==1 for c in state['comparisons'])
   assert state['completed_kernel_rank_count']==64 and state['cases'][0]['metrics']['mean_us']==187.5
   calls.clear()
   with patch.object(retry_bastion,'ROOT',root),contextlib.redirect_stdout(io.StringIO()):assert retry_bastion.main()==0
   assert not calls,'Completed comparison must not replay'


def timeout_scenario():
 with tempfile.TemporaryDirectory() as directory:
  root=Path(directory);(root/'deployment-state.json').write_text(json.dumps(dict(pass_=True,commits=retry_bastion.COMMITS)))
  error=RuntimeError('Did not acquire all eight idle hosts within 1800 seconds')
  with patch.object(retry_bastion,'ROOT',root),patch.object(retry_bastion,'cleanup_evidence',return_value=[]),patch.object(controller,'acquire',side_effect=error) as acquire,patch.object(controller,'occupancy',return_value=dict(summary=dict(idle=0,busy=64,unknown=0))),patch.object(retry_bastion.time,'sleep') as sleep,contextlib.redirect_stdout(io.StringIO()) as capture:
   assert retry_bastion.main()==1
  state=json.loads(capture.getvalue());assert state['stage']=='stopped_resource_wait_timeout' and state['resource_wait_timeout_seconds']==1800
  assert acquire.call_count==1 and not sleep.called and not state['continue_required']
  assert controller.RESOURCE_WAIT_SECONDS==1800 and retry_bastion.RESOURCE_WAIT_SECONDS==1800


def main():
 scenario();scenario(kernel_failure=True);timeout_scenario()
 for branch in retry_bastion.COMMITS:
  case=controller.summarize(rows(256,branch),branch,256,'baseline');assert case['commit']==retry_bastion.COMMITS[branch]
  changed=rows(256,branch);changed[0]['commit']='bad'
  try:controller.summarize(changed,branch,256,'baseline')
  except AssertionError:pass
  else:raise AssertionError('Wrong commit accepted')
 incomplete=rows(256);incomplete[0]['megamoe_kernel_completed']=False
 try:controller.summarize(incomplete,'faststart',256,'baseline')
 except AssertionError:pass
 else:raise AssertionError('Kernel completion evidence required')
 node=dict(exit_code=125,abort_request=dict(reason='unknown_occupancy_or_mapping'),rows=[dict(stage='init_dist',fused_launch_requested=False)])
 assert classify([node])['retry']
 hard=copy.deepcopy(node);hard['rows'][0].update(fused_launch_requested=True,error_type='RuntimeError',error_head='AICore exception 507035')
 assert not classify([hard])['retry'] and classify([hard])['kind']=='kernel_execution_failure_suspected'
 hard=copy.deepcopy(node);hard['kernel_indicators']=['own-run plog: vector core exception']
 assert not classify([hard])['retry']
 generic=dict(exit_code=1,rows=[dict(stage='correctness',fused_launch_requested=True,error_type='RuntimeError',error='unknown launch failure')])
 assert not classify([generic])['retry']
 def audit_source(host,source,timeout=30):
  ast.parse(source);assert '\x00' not in source
  return dict(active_task_processes=[])
 with patch.object(controller,'ssh',side_effect=audit_source):assert len(retry_bastion.cleanup_evidence())==8
 captured=[]
 def capture_collect(host,source,timeout=30):
  tree=ast.parse(source)
  for node in ast.walk(tree):
   if isinstance(node,ast.keyword) and node.arg=='input' and isinstance(node.value,ast.Constant):ast.parse(node.value.value)
  captured.append(source);return dict(rows=[])
 with patch.object(controller,'ssh',side_effect=capture_collect):controller.collect('host',0,'run')
 assert captured
 for node in range(8):
  with patch.object(controller,'ssh',side_effect=capture_collect):controller.collect('host',node,'run')
  assert "abort-node" in captured[-1] and "abort-request.json" not in captured[-1]
 for p in Path(__file__).parent.glob('*.py'):ast.parse(p.read_text())
 print(json.dumps(dict(pass_=True,npu_initialized=False,checks=['30-minute wait timeout ends the round without retry','conflict retries same case after cleanup and 30s','successful cases not replayed','kernel correctness fault overrides conflict and stops','device exception overrides conflict','unclassified post-launch failure stops','fault record retained','rank maximum statistics','nested remote scripts parse'])))

if __name__=='__main__':main()
