"""Reuse prepared host84 P2/P3; bounded idle admission, never replay old cases."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
CODE=r'''
import contextlib,io,json,shlex,subprocess,time
from pathlib import Path
parent=Path('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1')
root=parent/'ab-prepared-resume-v2';assert not root.exists(),'Inspect saved state; no replay'
# Previous task effects must be known and inactive before creating a new pair.
p=parent/'ab-clean-receipt.json'
old=json.loads(p.read_text());assert old['status']=='WAITING_FOR_IDLE'
assert all(not v.get('active') and not v.get('results') and not v.get('device_launch') for v in old.get('cases',{}).values())
root.mkdir();receipt=root/'pair-receipt.json'
state=dict(status='PREPARING',host='90.90.93.84',bs=256,baseline_reexecuted=False,cases={},checks=0,interval_seconds=300)
def save():receipt.write_text(json.dumps(state,indent=2))
save()
try:
 variants=[('p2','af8327766fe15646ecb4fbf169c40ed353d04b27',3),('p3','b9eaad13e11e2f47f369e5e5ff8e216842ddd126',4)]
 common=json.loads((parent/'p3-build-clean-v1/prepare-receipt.json').read_text());framework=None
 for label,rev,abi in variants:
  build=parent/(label+'-build-clean-v1');p=json.loads((build/'prepare-receipt.json').read_text());cfg=json.loads((build/'config.json').read_text())
  assert p['status']=='PREPARED' and p['revision']==rev and p['plan_abi']==abi
  case_root=root/label;case_root.mkdir();cfg.update(root=str(case_root),bs=256);(case_root/'config.json').write_text(json.dumps(cfg,indent=2))
  p.update(root=str(case_root),harness=common['harness'],harness_revision=common['revision'],device_launch=False)
  (case_root/'prepare-receipt.json').write_text(json.dumps(p,indent=2));exec(DIAGNOSTICS,dict(root=case_root,p=p))
  py=p['runtimes']['wave']['python']
  probe='import hashlib,json,runpy,torch,torch_npu,pytest;from pathlib import Path;from deep_ep._native import require_native;n=require_native("host84 prepared AB");assert n.low_latency_clock_alignment_version==2;runpy.run_path('+repr(str(Path(p['harness']).parents[1]/'elastic/test_dispatch.py'))+');assert not torch.npu.is_initialized();print(json.dumps(dict(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),sdk_sha256=hashlib.sha256(Path(n.shmem_library_path()).read_bytes()).hexdigest())))'
  prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'
  q=subprocess.run(['bash','--noprofile','--norc','-c',prefix+shlex.join([py,'-c',probe])],capture_output=True,text=True,timeout=90,cwd=case_root)
  (case_root/'preflight.stdout.log').write_text(q.stdout);(case_root/'preflight.stderr.log').write_text(q.stderr);assert q.returncode==0,'CPU transitive dependency preflight failed'
  meta=json.loads(q.stdout);assert meta['sdk_sha256']=='8c703e123bf3981836ee067d598a0957acca8a8d00e8ef7ef8783f08b5516cb8'
  if framework is None:framework=meta
  assert framework==meta
 state['framework']=framework;save()
 deadline=time.monotonic()+3600
 for label,rev,abi in variants:
  while True:
   state.update(status='WAITING_FOR_IDLE',phase=label);state['checks']+=1;save()
   env=dict(ROOT=str(root/label),EXPECTED_REV=rev,EXPECTED_ABI=abi,CASES=[dict(name='reduce8-mem-w32-o6',mode='reduce8',fm='mem',wave_tokens=32,clos_owners=6)],CHECKER=CHECKER,__name__='host84_prepared_ab')
   exec(COMPACT,env);exec(OBSERVER,env);out=io.StringIO()
   with contextlib.redirect_stdout(out):
    try:exec(compile(RUNNER,'host84_prepared_case','exec'),env)
    except SystemExit as exc:exitcode=exc.code
   r=json.loads(out.getvalue());state['cases'][label]=r;save()
   if r['status']=='PASS':break
   if r['status']!='WAITING_FOR_IDLE' or time.monotonic()>=deadline:
    state['status']=r['status'];save();print(json.dumps(state,separators=(',',':')));raise SystemExit(1)
   time.sleep(min(300,max(0,deadline-time.monotonic())))
 state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save();s=json.dumps(state,separators=(',',':'));assert len(s.encode())<=4096;print(s);raise SystemExit(0 if state['status']=='PASS' else 1)
'''
s=(HERE/'remote_run_wave_p2p3_clockv2_ab_case.py').read_text()
a=s.index("state['historical_baseline']=");b=s.index('\n',a)
s=s[:a]+"state['comparison_scope']='Same-host P2 vs P3, BS256 Combine kernel only; no baseline rerun'"+s[b:]
needle='   while proc.poll() is None and time.monotonic()<deadline:time.sleep(2)';assert s.count(needle)==1
s=s.replace(needle,'   next_observation=0\n   while proc.poll() is None and time.monotonic()<deadline:\n    if time.monotonic()>=next_observation:\n     record_observation(root,state,proc.pid);save();next_observation=time.monotonic()+5\n    time.sleep(2)')
a=s.index('text=json.dumps(report,separators=');s=s[:a]+"report['process_observation']=state.get('process_observation',{})\n"+s[a:]
code='RUNNER='+repr(s)+'\n'
for key,file in [('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py'),('OBSERVER','gate0_process_observer.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+=CODE
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=6600)
Path('host84-prepared-pair.stdout.log').write_text(q.stdout);Path('host84-prepared-pair.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','error_type','cases']}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_PAIR_LOGS')
 raise AssertionError('Host84 prepared pair stopped; preserve saved state: '+json.dumps(detail,separators=(',',':'))[:2000])
d=json.loads(q.stdout);assert d['status']=='PASS' and len(d['cases'])==2;print(q.stdout.strip())
