"""Build fixed P2/P3 against host84's own framework, then run BS256 once each."""
import hashlib,json,runpy,shlex,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
ROOT='/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1'
source=find_ssh('90.90.93.81');target=find_ssh('90.90.93.84')
# Reuse the completed green source export; never recreate or replay its effects.
READ_EXPORT="from pathlib import Path;import hashlib,json;p=Path('/root/deepep-build-validation/ep16-p2p3-native212-host184-export-v1/sources.tar.gz');assert p.is_file();print(json.dumps(dict(status='PREPARED',archive=str(p),bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest())))"
q=subprocess.run([*source,'python3 -'],input=READ_EXPORT,capture_output=True,text=True,timeout=90)
assert q.returncode==0,'Read saved source export failed'
export=json.loads(q.stdout);assert export['status']=='PREPARED'
# Framework preflight loads the selected CANN only inside this command.
PREFLIGHT="import json,torch,torch_npu;assert not torch.npu.is_initialized();print(json.dumps(dict(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__))))"
command='bash --noprofile --norc -c '+shlex.quote('set -e\nsource /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'+shlex.join(['/root/miniforge3/envs/py311_luya/bin/python','-c',PREFLIGHT]))
q=subprocess.run([*target,command],capture_output=True,text=True,timeout=90)
Path('host84-framework.stdout.log').write_text(q.stdout);Path('host84-framework.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Host84 framework preflight failed; no build launched: '+'; '.join(x[:250] for x in q.stderr.splitlines() if any(k in x for k in ['ImportError','RuntimeError','ModuleNotFoundError','OSError']))[:600]
framework=json.loads(q.stdout)
archive=Path('p2p3-native-host84.tar.gz');assert not archive.exists()
with archive.open('wb') as stream:q=subprocess.run([*source,'cat -- '+shlex.quote(export['archive'])],stdout=stream,stderr=subprocess.PIPE,timeout=600)
assert q.returncode==0 and archive.stat().st_size==export['bytes'] and hashlib.sha256(archive.read_bytes()).hexdigest()==export['sha256']
code='ROOT='+repr(ROOT)+'\nARCHIVE_BYTES='+repr(export['bytes'])+'\nARCHIVE_SHA='+repr(export['sha256'])+'\n'+(HERE/'receive_p2p3_sources_host84_remote.py').read_text()
with archive.open('rb') as stream:q=subprocess.run([*target,'python3 -c '+shlex.quote(code)],stdin=stream,capture_output=True,timeout=600)
Path('native212-receive.stdout.log').write_bytes(q.stdout);Path('native212-receive.stderr.log').write_bytes(q.stderr)
assert q.returncode==0,'Source receipt stopped; inspect .84 state without replay'
for label in ['p2','p3']:
 overlay=json.loads((HERE/(label+'-clockv2-source-overlay.json')).read_text())
 build=dict(host='90.90.93.84',root=ROOT+'/'+label+'-build',old=ROOT+'/donor/'+label,sdk=ROOT+'/sdk')
 code='BUILD='+repr(build)+'\nOVERLAY='+repr(overlay)+'\n'+(HERE/('prepare_wave_'+label+'_clockv2_native212_remote.py')).read_text()
 q=subprocess.run([*target,'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
 Path('native212-'+label+'-build.stdout.log').write_text(q.stdout);Path('native212-'+label+'-build.stderr.log').write_text(q.stderr)
 if q.returncode:
  try:
   d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','error_type']};detail['first_errors']=(d.get('checks') or [{}])[-1].get('first_errors',[])[:2]
  except (ValueError,TypeError):detail=dict(status='READ_SAVED_BUILD_RECEIPT')
  raise AssertionError('Host84 '+label+' build stopped; no tests replayed: '+json.dumps(detail,separators=(',',':'))[:1000])
 d=json.loads(q.stdout);assert d['status']=='PREPARED' and d['revision']==overlay['revision']
RUN=r'''
import contextlib,hashlib,io,json,shlex,subprocess
from pathlib import Path
parent=Path(ROOT);receipt=parent/'ab-receipt.json';assert not receipt.exists()
state=dict(status='PREPARING',host='90.90.93.84',bs=256,clock_protocol=2,baseline_reexecuted=False,native_rebuilt=True,cases={},provenance={})
def save():receipt.write_text(json.dumps(state,indent=2))
save();hashes=None;framework=None
variants=[('p2','af8327766fe15646ecb4fbf169c40ed353d04b27',3),('p3','b9eaad13e11e2f47f369e5e5ff8e216842ddd126',4)]
case=dict(name='reduce8-mem-w32-o6',mode='reduce8',fm='mem',wave_tokens=32,clos_owners=6)
try:
 for label,revision,abi in variants:
  build=parent/(label+'-build');p=json.loads((build/'prepare-receipt.json').read_text());cfg=json.loads((build/'config.json').read_text())
  assert p['status']=='PREPARED' and p['revision']==revision and p['plan_abi']==abi
  assert cfg['host']=='90.90.93.84' and cfg['cann']=='/usr/local/Ascend/cann-9.2.T101'
  tests=Path(p['harness']).parents[1];current={f:hashlib.sha256((tests/f).read_bytes()).hexdigest() for f in ['ubx/test_combine.py','ubx/wave_combine_fixture.py','elastic/test_ep_low_latency.py']}
  if hashes is None:hashes=current
  assert current==hashes
  probe='import hashlib,json,torch,torch_npu,deep_ep;from pathlib import Path;from deep_ep._native import require_native;n=require_native("host84 A/B");lib=Path(n.shmem_library_path()).resolve();info=json.loads(Path(deep_ep.__file__).with_name("_build_info.json").read_text());assert n.low_latency_clock_alignment_version==2 and not torch.npu.is_initialized();print(json.dumps(dict(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),sdk_sha256=hashlib.sha256(lib.read_bytes()).hexdigest(),shmem_library_path=str(lib),built_framework=info["direct"],device_compiler_sha256=info["device_compiler_sha256"])))'
  prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'
  q=subprocess.run(['bash','--noprofile','--norc','-c',prefix+shlex.join([p['runtimes']['wave']['python'],'-c',probe])],capture_output=True,text=True,timeout=90,cwd=parent)
  (parent/(label+'-provenance.stdout.log')).write_text(q.stdout);(parent/(label+'-provenance.stderr.log')).write_text(q.stderr)
  assert q.returncode==0,'Host84 native import provenance failed'
  native=json.loads(q.stdout);assert native['torch']==TARGET_FRAMEWORK['torch'] and native['torch_npu']==TARGET_FRAMEWORK['torch_npu']
  for key in ['torch','torch_npu']:assert native[key]==native['built_framework'][key]
  assert native['sdk_sha256']=='8c703e123bf3981836ee067d598a0957acca8a8d00e8ef7ef8783f08b5516cb8'
  if framework is None:framework=native['built_framework']
  assert native['built_framework']==framework
  state['provenance'][label]=dict(revision=revision,wheel_sha256=p['runtimes']['wave']['wheel_sha256'],native=native)
  root=parent/(label+'-case');assert not root.exists();root.mkdir();cfg.update(root=str(root),bs=256)
  (root/'config.json').write_text(json.dumps(cfg,indent=2));p.update(root=str(root),device_launch=False,runtime_reused_from=str(build))
  (root/'prepare-receipt.json').write_text(json.dumps(p,indent=2));exec(DIAGNOSTICS,dict(root=root,p=p))
 save()
 for label,revision,abi in variants:
  state.update(status='RUNNING',phase=label);save()
  env=dict(ROOT=str(parent/(label+'-case')),EXPECTED_REV=revision,EXPECTED_ABI=abi,CASES=[case],CHECKER=CHECKER,__name__='native212_case');exec(COMPACT,env)
  captured=io.StringIO()
  with contextlib.redirect_stdout(captured):
   try:exec(compile(RUNNER,'native212_case','exec'),env)
   except SystemExit as exc:exitcode=exc.code
  text=captured.getvalue();(parent/(label+'-summary.json')).write_text(text);r=json.loads(text);state['cases'][label]=r;save()
  if exitcode:
   state['status']=r['status'];break
 else:state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save();text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096
print(text);raise SystemExit(0 if state['status']=='PASS' else 1)
'''
code='ROOT='+repr(ROOT)+'\nTARGET_FRAMEWORK='+repr(framework)+'\n'
for key,file in [('RUNNER','remote_run_wave_p2p3_clockv2_ab_case.py'),('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+=RUN
q=subprocess.run([*target,'python3 -'],input=code,capture_output=True,text=True,timeout=2500)
Path('native212-tests.stdout.log').write_text(q.stdout);Path('native212-tests.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','error_type','cases']}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_NATIVE212_STATE')
 raise AssertionError('Host84 A/B stopped; inspect state without replay: '+json.dumps(detail,separators=(',',':'))[:1800])
d=json.loads(q.stdout);assert d['status']=='PASS' and len(d['cases'])==2
print(q.stdout.strip())
