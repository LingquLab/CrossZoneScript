"""Transfer identical .81 wheels within green, then run one P2/P3 pair on .184."""
import hashlib,json,runpy,shlex,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
ROOT='/root/deepep-build-validation/ep16-p2p3-portable-host184-bs256-v1'
source=find_ssh('90.90.93.81');target=find_ssh('90.90.93.184')
# Preparation is private and CPU-only. No source-host device test is launched.
q=subprocess.run([*source,'python3 -'],input=(HERE/'export_p2p3_wheels_host81_remote.py').read_text(),capture_output=True,text=True,timeout=240)
Path('portable-export.stdout.log').write_text(q.stdout);Path('portable-export.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Portable export stopped; inspect saved export state without replay'
export=json.loads(q.stdout);assert export['status']=='PREPARED' and export['bytes']<=512*1024*1024
archive=Path('p2p3-portable-host184.tar.gz');assert not archive.exists()
with archive.open('wb') as f:
 q=subprocess.run([*source,'cat -- '+shlex.quote(export['archive'])],stdout=f,stderr=subprocess.PIPE,timeout=300)
assert q.returncode==0 and archive.stat().st_size==export['bytes']
assert hashlib.sha256(archive.read_bytes()).hexdigest()==export['sha256']
code='ROOT='+repr(ROOT)+'\nARCHIVE_BYTES='+repr(export['bytes'])+'\nARCHIVE_SHA='+repr(export['sha256'])+'\nDIAGNOSTICS='+repr((HERE/'prepare_clockv2_evidence_remote.py').read_text())+'\n'+(HERE/'install_p2p3_portable_host184_remote.py').read_text()
command='python3 -c '+shlex.quote(code);assert len(command)<30000
with archive.open('rb') as stream:q=subprocess.run([*target,command],stdin=stream,capture_output=True,timeout=900)
Path('portable-install.stdout.log').write_bytes(q.stdout);Path('portable-install.stderr.log').write_bytes(q.stderr)
assert q.returncode==0,'Portable runtime setup stopped; inspect .184 prepare receipt without replay'
prepared=json.loads(q.stdout);assert prepared['status']=='PREPARED' and not prepared['device_launch']
RUN=r'''
import contextlib,io,json
from pathlib import Path
parent=Path(ROOT);prep=json.loads((parent/'prepare-receipt.json').read_text());assert prep['status']=='PREPARED'
receipt=parent/'ab-receipt.json';assert not receipt.exists(),'Preserve prior test effects'
state=dict(status='STARTING',host='90.90.93.184',bs=256,clock_protocol=2,baseline_reexecuted=False,native_rebuilt=False,source_host='90.90.93.81',cases={},provenance=prep['provenance'])
def save():receipt.write_text(json.dumps(state,indent=2))
save()
variants=[('p2','af8327766fe15646ecb4fbf169c40ed353d04b27',3),('p3','b9eaad13e11e2f47f369e5e5ff8e216842ddd126',4)]
case=dict(name='reduce8-mem-w32-o6',mode='reduce8',fm='mem',wave_tokens=32,clos_owners=6)
try:
 for label,revision,abi in variants:
  state.update(status='RUNNING',phase=label);save()
  env=dict(ROOT=str(parent/label),EXPECTED_REV=revision,EXPECTED_ABI=abi,CASES=[case],CHECKER=CHECKER,__name__='portable_ab_case')
  exec(COMPACT,env);captured=io.StringIO()
  with contextlib.redirect_stdout(captured):
   try:exec(compile(RUNNER,'portable_ab_case','exec'),env)
   except SystemExit as exc:exitcode=exc.code
  text=captured.getvalue();(parent/(label+'-summary.json')).write_text(text);r=json.loads(text)
  state['cases'][label]=r;save()
  if exitcode:
   state['status']=r['status'];break
 else:state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save();text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096
print(text);raise SystemExit(0 if state['status']=='PASS' else 1)
'''
code='ROOT='+repr(ROOT)+'\n'
for key,file in [('RUNNER','remote_run_wave_p2p3_clockv2_ab_case.py'),('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+=RUN
q=subprocess.run([*target,'python3 -'],input=code,capture_output=True,text=True,timeout=2500)
Path('portable-tests.stdout.log').write_text(q.stdout);Path('portable-tests.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:
  d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','error_type','cases']}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_HOST184_STATE')
 raise AssertionError('Portable test stopped; inspect saved state without replay: '+json.dumps(detail,separators=(',',':'))[:1800])
d=json.loads(q.stdout);assert d['status']=='PASS' and len(d['cases'])==2
print(q.stdout.strip())
