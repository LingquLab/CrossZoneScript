"""Verify the failed attempt is closed, stage the startup fix, then run once."""
import base64
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ep16_smoke'))
from auth import run_jump

folder = Path(__file__).parent
revision = 'f39d2ea4898dbaca691c15a14c8ae6c33405592b'
check = '''import json
from pathlib import Path
p=Path('/dev/shm/ep32-controller-4abdd6b8-urma-v1/result.json')
r=json.loads(p.read_text())
assert r['status']=='NOT_PASS' and len(r['cleanup'])==4
assert all(n['owned_remaining']==0 for n in r['cleanup'])
assert all(n['status']=='EXITED' and n['exit']==1 for n in r['states'])
print(json.dumps(dict(prior_closed=True)))
'''
assert json.loads(run_jump('python3 -', input_data=check.encode(), timeout=30))['prior_closed']
clone = Path(tempfile.mkdtemp(prefix='ep32-urma-startup-'))
r = subprocess.run(['git','-c','core.autocrlf=false','clone','--depth','2','--branch',
                    'feat/ep32-mem-destination-probe',
                    'https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git',str(clone)],
                   capture_output=True,timeout=120)
assert r.returncode == 0, 'Startup revision clone failed'
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=clone,text=True).strip() == revision
native = subprocess.check_output(['git','diff','75e09b844c59f304e5becfd04eda1f6b29910449',revision,
    '--','csrc','deep_gemm','tests/ep32_urma_probe/kernel.asc',
    'tests/ep32_urma_probe/launcher.cpp','tests/ep32_urma_probe/model.py'],cwd=clone)
assert not native, 'Native source changed; a rebuild is required'
runner = (clone / 'tests/ep32_urma_probe/runner.py').read_text()
compile(runner, 'startup_runner', 'exec')
node64 = base64.b64encode((folder / 'prepare_v2_node.py').read_bytes()).decode()
remote = '''import base64,concurrent.futures,json,shlex,subprocess
from pathlib import Path
node64=NODE64
payload=PAYLOAD
def prior_state(i):
 probe="import json;from pathlib import Path;p=Path('/dev/shm/ep32-urmaprobe-4abdd6b8-v2-node"+str(i)+"');print(json.dumps(dict(node="+str(i)+",stage_exists=p.exists())))"
 command='docker exec deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(probe)
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],capture_output=True,text=True,timeout=20)
 assert r.returncode==0,'Cannot verify prior preparation state on node '+str(i)
 return json.loads(r.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
 prior=list(pool.map(prior_state,range(4)))
assert all(not row['stage_exists'] for row in prior),'Existing v2 preparation state: '+json.dumps(prior)
def prepare(i):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 command='docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)+' '+str(i)
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],input=payload,capture_output=True,text=True,timeout=100)
 assert r.stdout.strip(),'No startup preparation receipt on node '+str(i)
 row=json.loads(r.stdout);row['remote_exit']=r.returncode
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
 rows=list(pool.map(prepare,range(4)))
result=dict(nodes=rows,all_prepared=all(r['status']=='PREPARED' and r['remote_exit']==0 for r in rows),npu_started=False)
Path('/dev/shm/ep32-urma-prepare-4abdd6b8-v1/startup-v2.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
'''.replace('NODE64',repr(node64)).replace('PAYLOAD',repr(json.dumps(dict(revision=revision,runner=runner))))
record = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=150))
destination = Path('D:/project/moegaMoePod/benchMark测试/ep32-urmaprobe-20261216')
destination.mkdir(parents=True, exist_ok=True)
(destination / 'prepare-v2.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
if not record['all_prepared']:
    print(json.dumps(record))
    raise SystemExit(1)
runpy.run_path(str(folder / 'run_v2_green.py'), run_name='__main__')
