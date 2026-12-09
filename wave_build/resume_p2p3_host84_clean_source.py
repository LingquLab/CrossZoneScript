"""Build both revisions with the proven command-local linker path, then test BS256."""
import ast,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
ROOT='/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1'
ssh=find_ssh('90.90.93.84')
PRECHECK=r'''
import json,shlex,subprocess
from pathlib import Path
root=Path(ROOT)
p=json.loads((root/'p2-build-linkfix-v1/prepare-receipt.json').read_text());assert p['status']=='FAIL' and p['phase']=='native-wheel'
assert 'Refusing to replace non-link source artifact:' in (root/'p2-build-linkfix-v1/native-wheel.log').read_text(errors='replace')
s=json.loads((root/'linker-smoke-v1/receipt.json').read_text());assert s['status']=='PASS' and s['device_launch'] is False
assert s['selected_flags']==['-L/usr/local/Ascend/cann-9.2.T101/lib64']
assert all(not (root/name).exists() for name in ['ab-receipt.json','ab-linkfix-receipt.json','ab-clean-receipt.json'])
for name in ['p2-case','p3-case','p2-build-clean-v1','p3-build-clean-v1']:assert not (root/name).exists(),'Preserve prior effects'
probe='import json,torch,torch_npu;assert not torch.npu.is_initialized();print(json.dumps(dict(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__))))'
command='source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'+shlex.join(['/root/miniforge3/envs/py311_luya/bin/python','-c',probe])
q=subprocess.run(['bash','--noprofile','--norc','-c',command],capture_output=True,text=True,timeout=60)
assert q.returncode==0;print(q.stdout.strip())
'''
q=subprocess.run([*ssh,'python3 -'],input='ROOT='+repr(ROOT)+'\n'+PRECHECK,capture_output=True,text=True,timeout=90)
Path('clean-precheck.stdout.log').write_text(q.stdout);Path('clean-precheck.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Link-fix precheck stopped; inspect saved state'
framework=json.loads(q.stdout)
for label in ['p2','p3']:
 overlay=json.loads((HERE/(label+'-clockv2-source-overlay.json')).read_text())
 build=dict(host='90.90.93.84',root=ROOT+'/'+label+'-build-clean-v1',old=ROOT+'/donor/'+label,sdk=ROOT+'/sdk')
 code='BUILD='+repr(build)+'\nOVERLAY='+repr(overlay)+'\n'+(HERE/('prepare_wave_'+label+'_host84_clean_remote.py')).read_text()
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
 Path('clean-'+label+'-build.stdout.log').write_text(q.stdout);Path('clean-'+label+'-build.stderr.log').write_text(q.stderr)
 if q.returncode:
  try:
   d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','error_type']};detail['errors']=(d.get('checks') or [{}])[-1].get('first_errors',[])[:2]
  except (ValueError,TypeError):detail=dict(status='READ_SAVED_LINKFIX_BUILD')
  raise AssertionError('Link-fix build stopped: '+json.dumps(detail,separators=(',',':'))[:1000])
 d=json.loads(q.stdout);assert d['status']=='PREPARED' and d['revision']==overlay['revision']
# Reuse the pinned, common host84 A/B logic, changing only build-root names.
tree=ast.parse((HERE/'build_run_p2p3_bs256_host84.py').read_text())
runs=[ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='RUN' for t in n.targets)]
assert len(runs)==1
run=runs[0].replace("receipt=parent/'ab-receipt.json'","receipt=parent/'ab-clean-receipt.json'").replace("build=parent/(label+'-build')","build=parent/(label+'-build-clean-v1')")
assert run!=runs[0];compile(run,'host84-clean-ab','exec')
code='ROOT='+repr(ROOT)+'\nTARGET_FRAMEWORK='+repr(framework)+'\n'
for key,file in [('RUNNER','remote_run_wave_p2p3_clockv2_ab_case.py'),('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+=run
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=2500)
Path('clean-tests.stdout.log').write_text(q.stdout);Path('clean-tests.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','error_type','cases']}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_LINKFIX_CASES')
 raise AssertionError('Host84 A/B stopped; inspect without replay: '+json.dumps(detail,separators=(',',':'))[:1800])
d=json.loads(q.stdout);assert d['status']=='PASS' and len(d['cases'])==2
d['build_linker_flags']=['-L/usr/local/Ascend/cann-9.2.T101/lib64'];text=json.dumps(d,separators=(',',':'));assert len(text.encode())<=4096
print(text)
