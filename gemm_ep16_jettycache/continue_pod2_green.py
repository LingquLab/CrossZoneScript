"""准备 pod2 两机，并在已有批次结束后接续，避免重复占用 NPU。"""
import json
from pathlib import Path
import subprocess
import sys

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-jettycache-20261216')
native=json.loads((base/'native-build-v1.json').read_text(encoding='utf-8'))
assert native['status']=='PREPARED' and native['native_rebuilt'] is True
completed=subprocess.run([sys.executable,str(folder/'prepare_pod2_green.py')],capture_output=True,text=True,encoding='utf-8',timeout=900)
for suffix,content in [('stdout',completed.stdout),('stderr',completed.stderr)]:
    with (base/('pod2-prepare-v1.'+suffix+'.log')).open('x',encoding='utf-8') as stream:stream.write(content)
if completed.returncode:
    print(json.dumps(dict(phase='POD2_PREPARATION_FAILED',npu_started=False)))
    if completed.stderr:print(completed.stderr[-1000:],file=sys.stderr)
    raise SystemExit(completed.returncode)
prepared=json.loads(completed.stdout)
assert prepared['status']=='PREPARED' and prepared['eligible_pods']==['pod2']
assert all(n['binary_sha256']['ep16/src/deep_gemm/_C.cpython-312-aarch64-linux-gnu.so']==native['extension_sha256'] for n in prepared['nodes'] if n['ready16'])
remote='''import json,time
from pathlib import Path
old=Path('/dev/shm/gemm-ep16-jettycache-4abdd6b8-run-v1')
stage=Path('/dev/shm/gemm-ep16-jettycache-pod2-continuation-4abdd6b8-v1');stage.mkdir(exist_ok=False)
deadline=time.monotonic()+1000
while time.monotonic()<deadline:
 p=old/'result.json'
 if p.exists():
  prior=json.loads(p.read_text())
  result=dict(phase='PRIOR_RUN_COMPLETED' if prior.get('npu_started') else 'READY_FOR_POD2',prior=prior)
  if not prior.get('npu_started'):assert prior['phase']=='WAITING_IDLE_WINDOW_ENDED'
  break
 p=old/'status.json'
 r=json.loads(p.read_text()) if p.exists() else {}
 (stage/'status.json').write_text(json.dumps(dict(phase='WAITING_PRIOR_CONTROLLER',prior_phase=r.get('phase'),prior_npu_started=r.get('npu_started'))))
 time.sleep(5)
else:result=dict(phase='PRIOR_CONTROLLER_STILL_PENDING',npu_started=False)
(stage/'result.json').write_text(json.dumps(result,indent=2))
compact=dict(result)
if 'prior' in compact:compact['prior']={k:v for k,v in compact['prior'].items() if k not in ['states','verification','occupancy','launch']}
print(json.dumps(compact))
'''
state=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=1040))
(base/'pod2-continuation-v1.json').write_text(json.dumps(state,indent=2),encoding='utf-8')
if state['phase']!='READY_FOR_POD2':
    print(json.dumps(state));raise SystemExit(0)
source=(folder/'run_green.py').read_text(encoding='utf-8')
source=source.replace('ATTEMPT = 1','ATTEMPT = 2').replace("ALLOWED_PODS = ['pod1']","ALLOWED_PODS = ['pod2']")
source=source.replace('prepared-v1.json','prepared-pod2-v1.json')
source=source.replace("controller = (folder/'controller.py').read_text(encoding='utf-8')",
    "controller = (folder/'controller.py').read_text(encoding='utf-8').replace('/dev/shm/gemm-ep16-jettycache-prepare-4abdd6b8-v1','/dev/shm/gemm-ep16-jettycache-pod2-prepare-4abdd6b8-v1')")
exec(compile(source,'selected-pod2-jettycache-run','exec'))
