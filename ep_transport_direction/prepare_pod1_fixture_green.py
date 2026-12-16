"""Prepare dedicated POD1 fixtures and deploy the already verified CPU bundle."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ep16_smoke'))
from auth import run_jump

folder=Path(__file__).parent
fixture64=base64.b64encode((folder/'pod1_fixture_node.py').read_bytes()).decode()
deploy_source=(folder/'deploy_node.py').read_text().replace('/ep-transport-4abdd6b8-v1','/ep-transport-4abdd6b8-v2')
compile(deploy_source,'pod1_deploy_v2','exec')
deploy64=base64.b64encode(deploy_source.encode()).decode()
remote='''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
fixture64=FIXTURE64
deploy64=DEPLOY64
base=Path('/dev/shm/ep-transport-prepare-4abdd6b8-v2')
prior=json.loads((base/'result.json').read_text())
assert prior['build']['status']=='BUILT' and prior['build']['build_exit']==0
assert prior['build']['revision']=='8b37b233b275103144ac78492db2892a860a4d5f'
bundle=(base/'bundle.tgz').read_bytes()
stage=Path('/dev/shm/ep-transport-pod1-fixture-4abdd6b8-v2');stage.mkdir(exist_ok=False)
def prepare(suffix):
 code='import base64;exec(base64.b64decode('+repr(fixture64)+'))'
 command='python3 -c '+shlex.quote(code)+' '+str(suffix)
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),command],capture_output=True,text=True,timeout=115)
 (stage/('fixture-%d.stdout.log'%suffix)).write_text(r.stdout)
 (stage/('fixture-%d.stderr.log'%suffix)).write_text(r.stderr)
 try:fixture=json.loads(r.stdout)
 except ValueError:return dict(host='7.248.102.'+str(suffix),status='NO_FIXTURE_RECEIPT',remote_exit=r.returncode,errors=r.stderr.splitlines()[-3:])
 if r.returncode or fixture.get('phase')!='CPU_FIXTURE_READY':return dict(fixture,status='FIXTURE_FAILED',remote_exit=r.returncode)
 code='import base64;exec(base64.b64decode('+repr(deploy64)+'))'
 command=shlex.join(['docker','exec','-i',fixture['container'],fixture['python_alias'],'-c',code,str(suffix)])
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),command],input=bundle,capture_output=True,timeout=100)
 (stage/('deploy-%d.stdout.log'%suffix)).write_bytes(r.stdout)
 (stage/('deploy-%d.stderr.log'%suffix)).write_bytes(r.stderr)
 try:row=json.loads(r.stdout)
 except ValueError:row=dict(host='7.248.102.'+str(suffix),status='NO_DEPLOY_RECEIPT',errors=r.stderr.decode(errors='replace').splitlines()[-3:])
 row.update(container=fixture['container'],python_alias=fixture['python_alias'],image_id=fixture['image_id'],remote_exit=r.returncode)
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(prepare,[55,56]))
record=dict(npu_started=False,build=prior['build'],nodes=rows,all_prepared=all(r.get('status')=='PREPARED' and r['remote_exit']==0 for r in rows))
(stage/'result.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
'''.replace('FIXTURE64',repr(fixture64)).replace('DEPLOY64',repr(deploy64))
compile(remote,'pod1_private_fixture_preparation','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=270))
destination=Path('D:/project/moegaMoePod/benchMark测试/transport-direction-20261216')
(destination/'pod1-prepared-v2.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
state=destination/'original-state-v1.json'
if state.exists():
 original=json.loads(state.read_text(encoding='utf-8'))
 record['original_task']={k:original[k] for k in ['phase','current','benchmark_status'] if k in original}
 record['original_task']['completed_cases']=len(original.get('cases',[]))
 if original.get('current'):
  current=original['current']
  assert current in ['original-urma-57to58-v1','original-mem-58to57-v1','original-urma-58to57-v1','original-mem-57to58-v1']
  observe = "import json;from pathlib import Path;p=Path('/dev/shm/ep-transport-controller-4abdd6b8-"+current+"/status.json');r=json.loads(p.read_text()) if p.exists() else dict(phase='CONTROLLER_STARTING');print(json.dumps({k:r[k] for k in ['phase','npu_started','status','error'] if k in r}))"
  try:record['original_task']['controller']=json.loads(run_jump('python3 -',input_data=observe.encode(),timeout=20))
  except Exception as exc:record['original_task']['observation_error']=type(exc).__name__
record['evidence_saved']=str(destination/'pod1-prepared-v2.json')
print(json.dumps(record))
if not record['all_prepared']:raise SystemExit(1)
