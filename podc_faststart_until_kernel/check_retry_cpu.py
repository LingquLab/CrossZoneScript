"""No hardware: conflict retries, error precedence, resume and completed-kernel evidence."""
import ast,contextlib,copy,io,json,tempfile
from pathlib import Path
from unittest.mock import patch
import controller,retry_bastion
from failure_kind import classify


def rows(bs):
 return [dict(rank=r,branch='faststart',bs=bs,mode='baseline',pass_=True,stage='complete',world=64,commit=retry_bastion.COMMIT,source_modified=False,source_patch=None,fused_launch_requested=True,faststart_kernel_completed=True,output_verified_after_measurement=True,correctness=dict(rounds=3,finite_output='PASS',repeated_output='PASS',mte_reference='PASS',expert_counts='PASS'),durations_us=[100+r+i for i in range(50)],clock_samples=[dict(reference_cycle=10000+i) for i in range(50)],verified_aligned_launches=106,max_measured_release_skew_us=.001,max_calibration_error_bound_us=2,alignment_rejections=[],rejected_alignment_count=0,total_fused_launches=106,calibration_retry_count=0) for r in range(64)]


def scenario(kernel_failure=False):
 with tempfile.TemporaryDirectory() as directory:
  root=Path(directory);(root/'deployment-state.json').write_text(json.dumps(dict(pass_=True,commits={'faststart':retry_bastion.COMMIT})))
  calls=[];sleeps=[];current={}
  class Client:
   def __init__(self):self.returncode=125 if len(calls)==1 else 0
   def communicate(self,timeout):return ('','')
  def acquire(args):calls.append(args);current['bs']=int(args[1]);return [Client() for _ in range(8)],[{}]
  def collect(host,node,run):
   data=rows(current['bs'])[node*8:(node+1)*8];abort=None
   if len(calls)==1:
    for row in data:row.update(pass_=False,stage='init_dist',fused_launch_requested=False,faststart_kernel_completed=False)
    if node==0:
     abort=dict(reason='unknown_occupancy_or_mapping',node='0')
     if kernel_failure:data[0].update(stage='correctness',fused_launch_requested=True,faststart_kernel_completed=True,error_type='AssertionError',error='URMA/MTE reference mismatch')
   return dict(rows=data,log='worker.log',abort_request=abort)
  with patch.object(retry_bastion,'ROOT',root),patch.object(retry_bastion,'cleanup_evidence',return_value=[]),patch.object(controller,'acquire',acquire),patch.object(controller,'collect',collect),patch.object(controller,'occupancy',return_value=dict(summary=dict(idle=64,busy=0,unknown=0))),patch.object(retry_bastion.time,'sleep',side_effect=sleeps.append),contextlib.redirect_stdout(io.StringIO()) as capture:
   code=retry_bastion.main()
  state=json.loads(capture.getvalue())
  if kernel_failure:
   assert code==1 and state['stage']=='stopped_kernel_correctness_failure' and len(calls)==1 and not sleeps
   assert (root/'fault-manifest.json').is_file() and (root/(state['active_run']+'-records.json')).is_file()
  else:
   assert code==0 and state['stage']=='benchmark_complete'
   assert [call[1] for call in calls]==['256','256','512','1024'] and sleeps==[30]
   assert [case['bs'] for case in state['cases']]==[256,512,1024]
   assert state['completed_kernel_rank_count']==64 and state['cases'][0]['metrics']['mean_us']==187.5


def main():
 scenario();scenario(kernel_failure=True)
 incomplete=rows(256);incomplete[0]['faststart_kernel_completed']=False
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
 print(json.dumps(dict(pass_=True,npu_initialized=False,checks=['conflict retries same case after cleanup and 30s','successful cases not replayed','kernel correctness fault overrides conflict and stops','device exception overrides conflict','unclassified post-launch failure stops','fault record retained','rank maximum statistics','nested remote scripts parse'])))

if __name__=='__main__':main()
