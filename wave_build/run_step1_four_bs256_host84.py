"""Prepare frozen baseline, then measure four BS256 controls on host84 only."""
import contextlib,io,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
capture=io.StringIO()
try:
 with contextlib.redirect_stdout(capture):runpy.run_path(str(HERE/'prepare_step1_baseline_host84.py'),run_name='__main__')
finally:Path('baseline-preparation-summary.log').write_text(capture.getvalue())
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
CODE=r'''
import contextlib,hashlib,io,json,shlex,subprocess,time
from pathlib import Path
parent=Path('/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v1')
root=parent/'measurements';assert not root.exists(),'Preserve Step1 evidence; inspect without replay';root.mkdir()
receipt=root/'step1-receipt.json';state=dict(status='PREPARING',host='90.90.93.84',bs=256,cases={},clock_protocol=2,sampled_isolation_pass=False)
def save():receipt.write_text(json.dumps(state,indent=2))
save()
case_specs=[('baseline','baseline','urma',32,6),('reduce8-mem-w32-o6','reduce8','mem',32,6),('4x4-urma-w32-o6','4x4','urma',32,6),('direct-urma-w256-o8','direct','urma',256,8)]
p3build=Path('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1')
common=json.loads((p3build/'prepare-receipt.json').read_text());assert common['status']=='PREPARED' and common['revision']=='b9eaad13e11e2f47f369e5e5ff8e216842ddd126'
try:
 framework=None
 for name,mode,fm,wave,owners in case_specs:
  build=parent/'baseline-build' if mode=='baseline' else p3build
  p=json.loads((build/'prepare-receipt.json').read_text());cfg=json.loads((build/'config.json').read_text());assert p['status']=='PREPARED'
  case_root=root/name;case_root.mkdir();cfg.update(root=str(case_root),bs=256);(case_root/'config.json').write_text(json.dumps(cfg,indent=2))
  p.update(root=str(case_root),harness=common['harness'],harness_revision=common['revision'],device_launch=False)
  (case_root/'prepare-receipt.json').write_text(json.dumps(p,indent=2));exec(DIAGNOSTICS,dict(root=case_root,p=p))
  runtime=p['runtimes']['baseline' if mode=='baseline' else 'wave']['python']
  probe='import hashlib,json,runpy,torch,torch_npu,pytest;from pathlib import Path;from deep_ep._native import require_native;n=require_native("Step1");assert n.low_latency_clock_alignment_version==2;runpy.run_path('+repr(str(Path(p['harness']).parents[1]/'elastic/test_dispatch.py'))+');assert not torch.npu.is_initialized();print(json.dumps(dict(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),sdk_sha256=hashlib.sha256(Path(n.shmem_library_path()).read_bytes()).hexdigest())))'
  prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'
  q=subprocess.run(['bash','--noprofile','--norc','-c',prefix+shlex.join([runtime,'-c',probe])],capture_output=True,text=True,timeout=90,cwd=case_root)
  (case_root/'preflight.stdout.log').write_text(q.stdout);(case_root/'preflight.stderr.log').write_text(q.stderr);assert q.returncode==0,'Transitive CPU preflight failed'
  meta=json.loads(q.stdout);assert meta['sdk_sha256']=='8c703e123bf3981836ee067d598a0957acca8a8d00e8ef7ef8783f08b5516cb8'
  if framework is None:framework=meta
  assert meta==framework
 state['framework']=framework;save();deadline=time.monotonic()+3600
 for name,mode,fm,wave,owners in case_specs:
  state.update(status='ADMITTING',phase=name);save()
  rev='048f743ef4330c1cce2d556aa4229b9a470a57a2' if mode=='baseline' else common['revision']
  case=dict(name=name,mode=mode,fm=fm,wave_tokens=wave,clos_owners=owners)
  while True:
   env=dict(ROOT=str(root/name),EXPECTED_REV=rev,EXPECTED_ABI=4,CASES=[case],CHECKER=CHECKER,__name__='step1_case');exec(COMPACT,env);exec(OBSERVER,env);out=io.StringIO()
   with contextlib.redirect_stdout(out):
    try:exec(compile(BASELINE_RUNNER if mode=='baseline' else P3_RUNNER,'step1_case','exec'),env)
    except SystemExit as exc:exitcode=exc.code
   r=json.loads(out.getvalue());state['cases'][name]=r;save()
   if r['status']=='PASS':break
   if r['status']!='WAITING_FOR_IDLE' or time.monotonic()>=deadline:
    state['status']=r['status'];save();print(json.dumps(state,separators=(',',':')));raise SystemExit(1)
   state['status']='WAITING_FOR_IDLE';save();time.sleep(min(300,max(0,deadline-time.monotonic())))
  obs=r.get('process_observation',{})
  if not obs.get('samples') or obs.get('unclassified_devices') or obs.get('unrecognized_devices'):
   state.update(status='ISOLATION_NOT_ESTABLISHED',sampled_isolation_pass=False);save();print(json.dumps(state,separators=(',',':')));raise SystemExit(1)
 else:state.update(status='PASS',sampled_isolation_pass=True)
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save();text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096;print(text);raise SystemExit(0 if state['status']=='PASS' else 1)
'''
def runner(file):
 s=(HERE/file).read_text();a=s.index("state['historical_baseline']=");b=s.index('\n',a);s=s[:a]+"state['comparison_scope']='Step1 same-host four BS256 Combine-kernel controls'"+s[b:]
 needle='   while proc.poll() is None and time.monotonic()<deadline:time.sleep(2)';assert s.count(needle)==1
 s=s.replace(needle,'   next_observation=0\n   while proc.poll() is None and time.monotonic()<deadline:\n    if time.monotonic()>=next_observation:\n     record_observation(root,state,proc.pid);save();next_observation=time.monotonic()+5\n    time.sleep(2)')
 a=s.index('text=json.dumps(report,separators=');s=s[:a]+"report['process_observation']=state.get('process_observation',{})\n"+s[a:]
 return s
code=''
for key,file in [('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py'),('OBSERVER','gate0_process_observer.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+='BASELINE_RUNNER='+repr(runner('remote_run_baseline_clockv2_bs256.py'))+'\nP3_RUNNER='+repr(runner('remote_run_wave_p2p3_clockv2_ab_case.py'))+'\n'+CODE
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=8400)
Path('step1-four.stdout.log').write_text(q.stdout);Path('step1-four.stderr.log').write_text(q.stderr);assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','error_type','cases']}
 except ValueError:detail=dict(status='READ_SAVED_STEP1_LOGS')
 raise AssertionError('Step1 stopped; preserve evidence: '+json.dumps(detail,separators=(',',':'))[:2600])
d=json.loads(q.stdout);assert d['status']=='PASS' and len(d['cases'])==4;print(q.stdout.strip())
