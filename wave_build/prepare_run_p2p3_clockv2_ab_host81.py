"""One serial P2/P3 BS256 comparison with shared host, SDK and clock-v2 gates."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
HOST='90.90.93.81'
P2='/root/deepep-build-validation/ep16-wave-p2-clockv2-build-af83277-host81-v1'
P3='/root/deepep-build-validation/ep16-wave-p3-clockv2-build-b9eaad1-host81-v1'
ROOT='/root/deepep-build-validation/ep16-wave-p2p3-clockv2-ab-host81-bs256-v1'
overlay=json.loads((HERE/'p2-clockv2-source-overlay.json').read_text())
PREFLIGHT=r'''
import hashlib,json
from pathlib import Path
p3=json.loads((Path(P3)/'prepare-receipt.json').read_text());assert p3['status']=='PREPARED' and p3['revision']=='b9eaad13e11e2f47f369e5e5ff8e216842ddd126'
prior=Path('/root/deepep-build-validation/ep16-wave-p3-clockv2-first4-b9eaad1-host81-bs256-v1/benchmark-receipt.json')
s=json.loads(prior.read_text());assert s['status']=='PASS' and s.get('active') is None
assert not Path(ROOT).exists() and not Path(P2).exists(),'A/B state exists; read saved evidence without replay'
p2old=json.loads((Path(BUILD['old'])/'prepare-receipt.json').read_text());cfg2=json.loads((Path(BUILD['old'])/'config.json').read_text());cfg3=json.loads((Path(P3)/'config.json').read_text())
assert cfg2['cann']==cfg3['cann'],'A/B requires matching CANN'
BUILD['sdk']=p3['sdk']
assert hashlib.sha256((Path(BUILD['sdk'])/'lib/libshmem.so').read_bytes()).hexdigest()==p3['runtimes']['wave']['sdk_lib_sha256']
'''
build=dict(host=HOST,root=P2,old='/root/deepep-build-validation/ep16-wave-p2-build-e95287b-host81-v1')
code='BUILD='+repr(build)+'\nP2='+repr(P2)+'\nP3='+repr(P3)+'\nROOT='+repr(ROOT)+'\nOVERLAY='+repr(overlay)+'\n'+PREFLIGHT+'\n'+(HERE/'prepare_wave_p2_clockv2_remote.py').read_text()
q=subprocess.run([*find_ssh(HOST),'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
Path('p2-clockv2-build.stdout.log').write_text(q.stdout);Path('p2-clockv2-build.stderr.log').write_text(q.stderr)
assert q.returncode==0,'P2-clockv2 build stopped; inspect saved build receipt, no A/B launched'
built=json.loads(q.stdout);assert built['status']=='PREPARED' and built['revision']==overlay['revision'] and built['plan_abi']==3
RUN=r'''
import contextlib,hashlib,io,json,shlex,subprocess,time
from pathlib import Path
parent=Path(ROOT);assert not parent.exists();parent.mkdir()
variants=[('p2',P2,P2REV,3),('p3',P3,'b9eaad13e11e2f47f369e5e5ff8e216842ddd126',4)]
case=dict(name='reduce8-mem-w32-o6',mode='reduce8',fm='mem',wave_tokens=32,clos_owners=6)
state=dict(status='PREPARING',host='90.90.93.81',bs=256,clock_protocol=2,baseline_reexecuted=False,cases={},provenance={})
def save(): (parent/'ab-receipt.json').write_text(json.dumps(state,indent=2))
save();sdk_hash=None;cann_path=None;harness_hashes=None
try:
 for label,buildpath,revision,abi in variants:
  build=Path(buildpath);p=json.loads((build/'prepare-receipt.json').read_text());cfg=json.loads((build/'config.json').read_text())
  assert p['status']=='PREPARED' and p['revision']==revision and p['plan_abi']==abi
  assert cfg['host']=='90.90.93.81'
  sha=hashlib.sha256((Path(p['sdk'])/'lib/libshmem.so').read_bytes()).hexdigest()
  if sdk_hash is None:sdk_hash=sha;cann_path=cfg['cann']
  assert sha==sdk_hash and cfg['cann']==cann_path
  probe='import hashlib,json,torch,torch_npu,deep_ep;from pathlib import Path;from deep_ep._native import require_native;n=require_native("A/B provenance");p=Path(n.shmem_library_path()).resolve();assert n.low_latency_clock_alignment_version==2;assert not torch.npu.is_initialized();print(json.dumps(dict(shmem_library_path=str(p),shmem_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),clock_protocol=n.low_latency_clock_alignment_version)))'
  prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'
  args=['bash','--noprofile','--norc','-c',prefix+shlex.join([p['runtimes']['wave']['python'],'-c',probe])]
  q=subprocess.run(args,capture_output=True,text=True,timeout=90,cwd=parent)
  (parent/(label+'-provenance.stdout.log')).write_text(q.stdout);(parent/(label+'-provenance.stderr.log')).write_text(q.stderr)
  assert q.returncode==0,'Native provenance check failed'
  native=json.loads(q.stdout);assert native['shmem_sha256']==sdk_hash
  # Harness/fixture bytes must match, not merely command-line settings.
  tests=Path(p['harness']).parents[1]
  hashes={f:hashlib.sha256((tests/f).read_bytes()).hexdigest() for f in ['ubx/test_combine.py','ubx/wave_combine_fixture.py','elastic/test_ep_low_latency.py']}
  if harness_hashes is None:harness_hashes=hashes
  assert hashes==harness_hashes,'A/B harness mismatch'
  state['provenance'][label]=dict(revision=revision,plan_abi=abi,cann=cfg['cann'],wheel_sha256=p['runtimes']['wave']['wheel_sha256'],sdk_sha256=sha,native=native,harness_sha256=hashes)
  root=parent/label;root.mkdir();cfg.update(root=str(root),bs=256)
  (root/'config.json').write_text(json.dumps(cfg,indent=2))
  p.update(root=str(root),bs=256,device_launch=False,runtime_reused_from=str(build))
  (root/'prepare-receipt.json').write_text(json.dumps(p,indent=2))
  # Same private diagnostic patch for both, with original calibration settings.
  exec(DIAGNOSTICS,dict(root=root,p=p))
 save()
 for label,buildpath,revision,abi in variants:
  state.update(status='RUNNING',phase=label);save()
  captured=io.StringIO();env=dict(ROOT=str(parent/label),EXPECTED_REV=revision,EXPECTED_ABI=abi,CASES=[case],CHECKER=CHECKER,__name__='ab_case')
  exec(COMPACT,env)
  with contextlib.redirect_stdout(captured):
   try:exec(compile(RUNNER,'p2p3-clockv2-case','exec'),env)
   except SystemExit as exc:exitcode=exc.code
  text=captured.getvalue();(parent/(label+'-summary.json')).write_text(text)
  result=json.loads(text);state['cases'][label]=result;save()
  if exitcode!=0:
   state['status']=result['status'];break
 else:state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save()
report={k:state[k] for k in ['status','host','bs','clock_protocol','baseline_reexecuted','cases']}
report['provenance']={label:{k:v[k] for k in ['revision','plan_abi','cann','sdk_sha256','native']} for label,v in state['provenance'].items()}
if 'error_type' in state:report['error_type']=state['error_type']
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
print(text);raise SystemExit(0 if state['status']=='PASS' else 1)
'''
code='P2='+repr(P2)+'\nP3='+repr(P3)+'\nROOT='+repr(ROOT)+'\nP2REV='+repr(overlay['revision'])+'\n'
for key,file in [('RUNNER','remote_run_wave_p2p3_clockv2_ab_case.py'),('COMPACT','compact_wave_receipt.py'),('CHECKER','check_npu_status.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+=RUN
q=subprocess.run([*find_ssh(HOST),'python3 -'],input=code,capture_output=True,text=True,timeout=2500)
Path('p2p3-clockv2-ab.stdout.log').write_text(q.stdout);Path('p2p3-clockv2-ab.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:
  d=json.loads(q.stdout);detail=dict(status=d.get('status'),error_type=d.get('error_type'),cases=d.get('cases',{}))
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_AB_RECEIPT')
 raise AssertionError('A/B stopped; preserve evidence without replay: '+json.dumps(detail,separators=(',',':'))[:1800])
d=json.loads(q.stdout);assert d['status']=='PASS' and len(d['cases'])==2
print(q.stdout.strip())
