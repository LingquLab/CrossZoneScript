"""Reuse .184 source/SDK, prove private linker path, build clean P2/P3 and test BS256."""
import ast,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
ROOT='/root/deepep-build-validation/ep16-p2p3-native212-host184-bs256-v1'
ssh=find_ssh('90.90.93.184')
def constant(file,name):
 tree=ast.parse((HERE/file).read_text())
 values=[ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id==name for t in n.targets)]
 assert len(values)==1;return values[0]
# The prior .184 attempt stopped during CPU linking; no GPU work can be replayed.
probe=constant('probe_host84_private_linker_flags.py','CODE').replace('ep16-p2p3-native-host84-bs256-v1','ep16-p2p3-native212-host184-bs256-v1').replace('90.90.93.84','90.90.93.184').replace('/usr/local/Ascend/cann-9.2.T101','/usr/local/Ascend/cann-9.3.0')
compile(probe,'host184-linker-probe','exec')
q=subprocess.run([*ssh,'python3 -'],input=probe,capture_output=True,text=True,timeout=420)
Path('host184-linker.stdout.log').write_text(q.stdout);Path('host184-linker.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Host184 CPU linker proof stopped; inspect preserved evidence'
d=json.loads(q.stdout);assert d['status']=='PASS' and d['selected_flags']==['-L/usr/local/Ascend/cann-9.3.0/lib64']
PRECHECK=r'''
import json,shlex,subprocess
from pathlib import Path
root=Path(ROOT)
assert not (root/'ab-receipt.json').exists() and not (root/'ab-clean-receipt.json').exists()
for name in ['p2-case','p3-case','p2-build-clean-v1','p3-build-clean-v1']:assert not (root/name).exists(),'Preserve prior effects'
# No prior .184 benchmark has been launched; use only fresh build/case roots.
probe='import json,torch,torch_npu;assert not torch.npu.is_initialized();print(json.dumps(dict(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__))))'
command='source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'+shlex.join(['/root/miniforge3/envs/py311_luya/bin/python','-c',probe])
q=subprocess.run(['bash','--noprofile','--norc','-c',command],capture_output=True,text=True,timeout=60)
assert q.returncode==0;print(q.stdout.strip())
'''
q=subprocess.run([*ssh,'python3 -'],input='ROOT='+repr(ROOT)+'\n'+PRECHECK,capture_output=True,text=True,timeout=90)
Path('host184-clean-precheck.stdout.log').write_text(q.stdout);Path('host184-clean-precheck.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Host184 clean precheck stopped'
framework=json.loads(q.stdout);assert framework['torch']=='2.12.0+cpu' and framework['torch_npu']=='2.12.0'
for label in ['p2','p3']:
 overlay=json.loads((HERE/(label+'-clockv2-source-overlay.json')).read_text())
 build=dict(host='90.90.93.184',root=ROOT+'/'+label+'-build-clean-v1',old=ROOT+'/donor/'+label,sdk=ROOT+'/sdk')
 # The shared helper derives CANN and its linker path from each donor config.
 code='BUILD='+repr(build)+'\nOVERLAY='+repr(overlay)+'\n'+(HERE/('prepare_wave_'+label+'_host84_clean_remote.py')).read_text()
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
 Path('host184-clean-'+label+'-build.stdout.log').write_text(q.stdout);Path('host184-clean-'+label+'-build.stderr.log').write_text(q.stderr)
 if q.returncode:
  try:
   d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','error_type']}
   # Avoid exporting optional CMake feature probes as if they were the cause.
   detail['error_log']='native-wheel.log retained on host184'
  except (ValueError,TypeError):detail=dict(status='READ_SAVED_HOST184_BUILD')
  raise AssertionError('Host184 clean build stopped: '+json.dumps(detail,separators=(',',':')))
 d=json.loads(q.stdout);assert d['status']=='PREPARED' and d['revision']==overlay['revision']
run=constant('build_run_p2p3_bs256_host84.py','RUN')
run=run.replace('90.90.93.84','90.90.93.184').replace('/usr/local/Ascend/cann-9.2.T101','/usr/local/Ascend/cann-9.3.0').replace("receipt=parent/'ab-receipt.json'","receipt=parent/'ab-clean-receipt.json'").replace("build=parent/(label+'-build')","build=parent/(label+'-build-clean-v1')")
compile(run,'host184-clean-ab','exec')
code='ROOT='+repr(ROOT)+'\nTARGET_FRAMEWORK='+repr(framework)+'\n'
for key,file in [('RUNNER','remote_run_wave_p2p3_clockv2_ab_case.py'),('CHECKER','check_npu_status.py'),('COMPACT','compact_wave_receipt.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+=run
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=2500)
Path('host184-clean-tests.stdout.log').write_text(q.stdout);Path('host184-clean-tests.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','error_type','cases']}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_HOST184_CASES')
 raise AssertionError('Host184 A/B stopped; inspect without replay: '+json.dumps(detail,separators=(',',':'))[:1800])
d=json.loads(q.stdout);assert d['status']=='PASS' and len(d['cases'])==2
d['build_linker_flags']=['-L/usr/local/Ascend/cann-9.3.0/lib64'];text=json.dumps(d,separators=(',',':'));assert len(text.encode())<=4096
print(text)
