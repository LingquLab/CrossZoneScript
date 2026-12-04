"""Recover the final HCCL receipt, or execute only a proven not-started final trial."""
import ast,contextlib,csv,hashlib,html,json,logging,math,runpy,tempfile,textwrap,time,warnings
from pathlib import Path
STATE=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
pointer=STATE/'strict32m-comparison-1.json'
receipt=json.loads(pointer.read_text(encoding='utf-8'));local=Path(receipt['result_directory'])
assert receipt['status']=='FAIL_NEEDS_SAVED_RECOVERY' and receipt['phase']=='HCCL_2'
assert receipt['error_class']=='AuthenticationException'
assert [(r['implementation'],r['trial']) for r in receipt['trials']]==[('Multi Jetty AllToAll',1),('HCCL AICPU AllToAll',1),('Multi Jetty AllToAll',2)]
original=STATE/'strict_alltoall_32m_compare-3f88122.py';source=original.read_bytes()
assert hashlib.sha256(source).hexdigest()=='cf764ca4cbd4671423f6af2cb68c8b0b2e60acd082c908926f5a9d4e809ec777'
tree=ast.parse(source);remote=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id=='HCCL_REMOTE')
remote_id=receipt['campaign_id']+'-hccl-2'
server_sha='c5fed0aa4135216ed55803d182aa188fe238c835994e316bfcbc81298e188b73'
PEER_BYTES=33554432;NONSELF_BYTES=503316480;FULL_BYTES=536870912

def save():
 raw=json.dumps(receipt,ensure_ascii=False,indent=2);pointer.write_text(raw,encoding='utf-8');(local/'controller-result.json').write_text(raw,encoding='utf-8')

with (local/'resume-controller.stderr').open('w',encoding='utf-8') as diagnostic,contextlib.redirect_stderr(diagnostic):
 warnings.filterwarnings('ignore',category=DeprecationWarning);logging.getLogger('paramiko').addHandler(logging.NullHandler());logging.getLogger('paramiko').propagate=False
 access=STATE/'benchmark_newhosts_access.py';assert hashlib.sha256(access.read_text().encode()).hexdigest()=='ed1dd10b684b00e79d7d8fbc63680bfa638305757a6c84d537cca6d9ae8c86bd'
 helpers=runpy.run_path(str(access))
 def execute(code,label,timeout):
  for attempt in range(4):
   try:return helpers['execute']('141.62.19.18',code,label,timeout)
   except helpers['paramiko'].AuthenticationException:
    if attempt==3:raise
    time.sleep(15)
 proof_path=local/'hccl-2-execution.json'
 if proof_path.is_file():
  executed=json.loads(proof_path.read_text());assert executed['exit']==0
  proof=executed['result'];recovery_mode='REUSED_SAVED_SUCCESSFUL_EXECUTION'
 else:
  code="import json\nfrom pathlib import Path\np=Path('/root/hccl_alltoall/performance-diagnosis')/"+repr(remote_id)+"\nr={'exists':p.exists(),'kernel_launch':False,'read_only':True}\nif (p/'result.json').is_file():r['saved_result']=json.loads((p/'result.json').read_text())\nprint(json.dumps(r))\n"
  checked=execute(code,'strict32m-hccl-2-before-resume',60)
  (local/'hccl-2-before-resume.json').write_text(json.dumps(checked,indent=2))
  assert checked['exit']==0,'Final trial state inspection failed; do not launch'
  state=checked['result']
  if state['exists']:
   proof=state.get('saved_result',{});assert proof.get('status')=='PASS','Existing trial is not a saved PASS; preserve it without another launch'
   executed={'host':'141.62.19.18','exit':0,'result':proof};recovery_mode='REUSED_REMOTE_SUCCESSFUL_EXECUTION'
  else:
   code='campaign_id='+repr(remote_id)+'\nexpected_sha='+repr(server_sha)+'\n'+remote
   executed=execute(code,'strict32m-hccl-2-resumed-once',1100)
   (local/'hccl-2-resume-execution.json').write_text(json.dumps(executed,indent=2))
   assert executed['exit']==0,'Final HCCL execution failed; inspect saved effects before repeating'
   proof=executed['result'];recovery_mode='EXECUTED_ONLY_PREVIOUSLY_NOT_STARTED_FINAL_TRIAL'
  proof_path.write_text(json.dumps(executed,indent=2))
 assert proof['status']=='PASS' and proof['system_topology_unchanged']
 trial=proof['trials'][0];native=trial['native_result'];assert native['status']=='PASS' and native['check_result']=='success'
 assert native['data_size_bytes']==FULL_BYTES and native['warmup']==20 and native['iterations']==20
 assert native['accelerator']=='aicpu_ts' and native['buffer_mib']==1024 and native['topology']=='ub-clos'
 assert len(native['cleanup'])==2 and all(not r['remaining_task_processes'] for r in native['cleanup'])
 routes=proof['route_evidence'][0]
 assert routes['link_counts'].get('interhost:LinkProtocol::UB_CTP')==8 and any('AicpuAllToAllSoleMesh' in line for line in routes['algorithm_lines'])
 server_run=trial['native_runs'][-1];target=local/'hccl-2';target.mkdir(exist_ok=True)
 for attempt in range(4):
  try:client=helpers['connect']('141.62.19.18');break
  except helpers['paramiko'].AuthenticationException:
   if attempt==3:raise
   time.sleep(15)
 try:
  sftp=client.open_sftp()
  try:
   for name in ('result.json','performance.csv','rank-0.stdout'):
    with sftp.open(server_run+'/'+name,'rb') as stream:raw=stream.read(2097153)
    assert len(raw)<=2097152;(target/name).write_bytes(raw)
  finally:sftp.close()
 finally:client.close()
 assert native['native_result_row'] in (target/'rank-0.stdout').read_text(errors='replace')
 avg_us=native['aveg_time_us'];assert math.isclose(native['alg_bandwidth_GBps'],FULL_BYTES/(avg_us*1000),rel_tol=2e-5)
 receipt['trials'].append({'implementation':'HCCL AICPU AllToAll','trial':2,'average_us':avg_us,
  'native_bandwidth_GBps':native['alg_bandwidth_GBps'],'native_bandwidth_definition':'full input 512 MiB / native ACL Event interval',
  'effective_nonself_GBps':NONSELF_BYTES/(avg_us*1000),'equivalent_full_input_GBps':FULL_BYTES/(avg_us*1000),
  'native_result_row':native['native_result_row'],'check':'success','cleanup_verified':True,'system_rootinfo_unchanged':True,
  'server_run':server_run,'route_evidence':routes,
  'timing_scope':'native -t0 Event interval / 20; warmup and correctness check excluded; may include Host submission gaps; includes self copy'})
 receipt['recovery']={'mode':recovery_mode,'earlier_error_class':receipt.pop('error_class'),'earlier_error_message':receipt.pop('error_message'),'completed_trials_repeated':False}
 save()
 # Reuse the exact original report logic after all four receipts are confirmed.
 text=source.decode();segment='  rows=receipt[\'trials\'];'+text.split("\n  rows=receipt['trials'];",1)[1].split('\n except BaseException',1)[0]
 exec(compile(textwrap.dedent(segment),'strict32m-original-report','exec'),globals())
output={k:receipt[k] for k in ('status','campaign_id','result_directory','parameters','trials','aggregate','summary_files','recovery')}
out=json.dumps(output,ensure_ascii=False);assert len(out.encode())<18000;print(out)
