"""Gate0: fresh same-host BS256 baseline and b9eaad1 on idle-admitted .188."""
import hashlib,json,runpy,shlex,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
ROOT='/root/deepep-build-validation/ep16-gate0-baseline-p3-host188-bs256-v1'
source=find_ssh('90.90.93.84');target=find_ssh('90.90.93.188')
# Fail early on source/runtime identity, before copying or compiling anything.
PRECHECK=r'''
import json,subprocess
from pathlib import Path
assert not Path(ROOT).exists(),'Gate0 state exists; inspect without replay'
p=Path('/root/deepep-build-validation/ep16-five-bench-f2d2240-host188-bs512-v1')
s=json.loads((p/'prepare-receipt.json').read_text());assert s['status']=='PREPARED'
assert s['runtimes']['baseline']['revision']=='a58af67c438e689ee9de3e3348a3c2e519513834'
assert Path(s['runtimes']['baseline']['source']).is_dir()
print(json.dumps(dict(status='READY',device_launch=False)))
'''
q=subprocess.run([*target,'python3 -'],input='ROOT='+repr(ROOT)+'\n'+PRECHECK,capture_output=True,text=True,timeout=90)
Path('gate0-188-precheck.stdout.log').write_text(q.stdout);Path('gate0-188-precheck.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Host188 historical source precheck stopped; no device launched'
read="from pathlib import Path;import hashlib,json;p=Path('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/sources.tar.gz');assert p.is_file();print(json.dumps(dict(archive=str(p),bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest())))"
q=subprocess.run([*source,'python3 -'],input=read,capture_output=True,text=True,timeout=90);assert q.returncode==0
archives={'sources':json.loads(q.stdout)}
export_command='/root/miniforge3/envs/py311_luya/bin/python -'
q=subprocess.run([*source,export_command],input=(HERE/'export_gate0_pytest_deps_host84.py').read_text(),capture_output=True,text=True,timeout=120)
Path('gate0-deps-export.stdout.log').write_text(q.stdout);Path('gate0-deps-export.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Private test-dependency export stopped; no device launched'
archives['testdeps']=json.loads(q.stdout)
local=[]
for name in ['sources','testdeps']:
 item=archives[name];file=Path('host188-'+name+'.tar.gz');assert not file.exists()
 with file.open('wb') as f:q=subprocess.run([*source,'cat -- '+shlex.quote(item['archive'])],stdout=f,stderr=subprocess.PIPE,timeout=600)
 assert q.returncode==0 and file.stat().st_size==item['bytes'] and hashlib.sha256(file.read_bytes()).hexdigest()==item['sha256'];local.append(file)
# Stream both archives in a fixed, checksummed order. Nothing is returned to blue.
code='ROOT='+repr(ROOT)+'\nARCHIVES='+repr(archives)+'\n'+(HERE/'receive_gate0_sources_host188_remote.py').read_text()
combined=Path('host188-input.bin');assert not combined.exists()
with combined.open('wb') as out:
 for file in local:
  with file.open('rb') as f:
   while True:
    chunk=f.read(1024*1024)
    if not chunk:break
    out.write(chunk)
with combined.open('rb') as stream:q=subprocess.run([*target,'python3 -c '+shlex.quote(code)],stdin=stream,capture_output=True,timeout=900)
Path('gate0-188-receive.stdout.log').write_bytes(q.stdout);Path('gate0-188-receive.stderr.log').write_bytes(q.stderr)
assert q.returncode==0,'Private source/dependency setup stopped; inspect preserved logs'
for label in ['baseline','p3']:
 file='baseline-clockv2-source-overlay.json' if label=='baseline' else 'p3-clockv2-source-overlay.json'
 overlay=json.loads((HERE/file).read_text());build=dict(host='90.90.93.188',root=ROOT+'/'+label+'-build',old=ROOT+'/donor/'+label,sdk=ROOT+'/sdk')
 code='BUILD='+repr(build)+'\nOVERLAY='+repr(overlay)+'\n'+(HERE/('prepare_gate0_'+label+'_host188_remote.py')).read_text()
 q=subprocess.run([*target,'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
 Path('gate0-188-'+label+'-build.stdout.log').write_text(q.stdout);Path('gate0-188-'+label+'-build.stderr.log').write_text(q.stderr)
 if q.returncode:
  try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','error_type']}
  except (ValueError,TypeError):detail=dict(status='READ_SAVED_BUILD_LOGS')
  raise AssertionError('Gate0 build stopped: '+json.dumps(detail,separators=(',',':')))
 assert json.loads(q.stdout)['status']=='PREPARED'
RUN=r'''
import contextlib,hashlib,io,json,shlex,subprocess
from pathlib import Path
parent=Path(ROOT);receipt=parent/'gate0-receipt.json';assert not receipt.exists()
state=dict(status='PREPARING',host='90.90.93.188',bs=256,clock_protocol=2,cases={},provenance={},gate0_environment_accepted=False)
def save():receipt.write_text(json.dumps(state,indent=2))
save();common=json.loads((parent/'p3-build/prepare-receipt.json').read_text())
harness=common['harness'];framework=None
variants=[('baseline','048f743ef4330c1cce2d556aa4229b9a470a57a2'),('p3','b9eaad13e11e2f47f369e5e5ff8e216842ddd126')]
try:
 for label,rev in variants:
  build=parent/(label+'-build');p=json.loads((build/'prepare-receipt.json').read_text());cfg=json.loads((build/'config.json').read_text())
  assert p['status']=='PREPARED' and p['revision']==rev and cfg['host']=='90.90.93.188'
  root=parent/(label+'-case');assert not root.exists();root.mkdir();cfg.update(root=str(root),bs=256)
  (root/'config.json').write_text(json.dumps(cfg,indent=2));p.update(root=str(root),device_launch=False,harness=harness,harness_revision=common['revision'])
  (root/'prepare-receipt.json').write_text(json.dumps(p,indent=2));exec(DIAGNOSTICS,dict(root=root,p=p))
  runtime=p['runtimes']['baseline' if label=='baseline' else 'wave']['python']
  # Import the actual transitive helper chain before any torchrun/NPU launch.
  probe='import hashlib,json,runpy,torch,torch_npu,pytest,deep_ep;from pathlib import Path;from deep_ep._native import require_native;n=require_native("Gate0");runpy.run_path('+repr(str(Path(p['harness']).parents[1]/'elastic/test_dispatch.py'))+');assert not torch.npu.is_initialized();assert n.low_latency_clock_alignment_version==2;lib=Path(n.shmem_library_path());info=json.loads(Path(deep_ep.__file__).with_name("_build_info.json").read_text());print(json.dumps(dict(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),pytest=pytest.__version__,sdk_sha256=hashlib.sha256(lib.read_bytes()).hexdigest(),built_framework=info["direct"],device_compiler_sha256=info["device_compiler_sha256"])))'
  prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'
  q=subprocess.run(['bash','--noprofile','--norc','-c',prefix+shlex.join([runtime,'-c',probe])],capture_output=True,text=True,timeout=90,cwd=root)
  (root/'preflight.stdout.log').write_text(q.stdout);(root/'preflight.stderr.log').write_text(q.stderr);assert q.returncode==0,'Transitive runtime helper preflight failed'
  meta=json.loads(q.stdout);assert meta['sdk_sha256']=='8c703e123bf3981836ee067d598a0957acca8a8d00e8ef7ef8783f08b5516cb8'
  for key in ['torch','torch_npu']:assert meta[key]==meta['built_framework'][key]
  if framework is None:framework=meta['built_framework']
  assert meta['built_framework']==framework
  state['provenance'][label]=dict(revision=rev,framework=meta,harness_revision=common['revision'])
 save()
 for label,rev in variants:
  state.update(status='RUNNING',phase=label);save()
  case=dict(name='baseline' if label=='baseline' else 'reduce8-mem-w32-o6',mode='baseline' if label=='baseline' else 'reduce8',fm='urma' if label=='baseline' else 'mem',wave_tokens=32,clos_owners=6)
  env=dict(ROOT=str(parent/(label+'-case')),EXPECTED_REV=rev,EXPECTED_ABI=4,CASES=[case],CHECKER=CHECKER,__name__='gate0_case');exec(COMPACT,env);exec(OBSERVER,env)
  textout=io.StringIO()
  with contextlib.redirect_stdout(textout):
   try:exec(compile(BASELINE_RUNNER if label=='baseline' else P3_RUNNER,'gate0_case','exec'),env)
   except SystemExit as exc:exitcode=exc.code
  result=json.loads(textout.getvalue());state['cases'][label]=result;save()
  if exitcode:
   state['status']=result['status'];break
 else:state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
# PASS here establishes the benchmark gates. Environment acceptance remains a
# subsequent assessment of latency distribution and sampled occupancy evidence.
save();text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096
print(text);raise SystemExit(0 if state['status']=='PASS' else 1)
'''
def observed_runner(file):
 s=(HERE/file).read_text();start=s.index("state['historical_baseline']=");end=s.index('\n',start)
 s=s[:start]+"state['comparison_scope']='Gate0 fresh same-host baseline and b9eaad1; no cross-host speedup claim'"+s[end:]
 needle='   while proc.poll() is None and time.monotonic()<deadline:time.sleep(2)';assert s.count(needle)==1
 s=s.replace(needle,'   next_observation=0\n   while proc.poll() is None and time.monotonic()<deadline:\n    if time.monotonic()>=next_observation:\n     record_observation(root,state,proc.pid);save();next_observation=time.monotonic()+5\n    time.sleep(2)')
 needle="report.update(bs=bs,device_launch=state['device_launch'],revision=prepared['revision'],baseline_reexecuted="
 # Report the bounded observation summary already retained in the full receipt.
 a=s.index('text=json.dumps(report,separators=');s=s[:a]+"report['process_observation']=state.get('process_observation',{})\n"+s[a:]
 return s
code='ROOT='+repr(ROOT)+'\n'
for key,file in [('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py'),('OBSERVER','gate0_process_observer.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+='BASELINE_RUNNER='+repr(observed_runner('remote_run_baseline_clockv2_bs256.py'))+'\nP3_RUNNER='+repr(observed_runner('remote_run_wave_p2p3_clockv2_ab_case.py'))+'\n'+RUN
q=subprocess.run([*target,'python3 -'],input=code,capture_output=True,text=True,timeout=3000)
Path('gate0-188-tests.stdout.log').write_text(q.stdout);Path('gate0-188-tests.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','error_type','cases']}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_GATE0_CASES')
 raise AssertionError('Gate0 stopped; inspect without replay: '+json.dumps(detail,separators=(',',':'))[:1800])
d=json.loads(q.stdout);assert d['status']=='PASS' and len(d['cases'])==2;print(q.stdout.strip())
