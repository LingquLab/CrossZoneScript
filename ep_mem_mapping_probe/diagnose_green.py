"""Read saved layout output and previous supervisor errors; no replay or cleanup."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ep16_smoke'))
from auth import run_jump

folder = Path(__file__).parent
node64 = base64.b64encode((folder / 'diagnose_node.py').read_bytes()).decode()
remote = '''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
node64=NODE64
def read(i):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),'python3 -c '+shlex.quote(code)+' '+str(i)],capture_output=True,text=True,timeout=35)
 assert r.returncode==0,'Layout diagnostic failed on node '+str(i)
 return json.loads(r.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 rows=list(pool.map(read,[0,1]))
p=Path('/dev/shm/ep-mapping-controller-4abdd6b8-v1/result.json')
controller=json.loads(p.read_text()) if p.exists() else dict(status='NO_RESULT')
controller={k:controller[k] for k in ['phase','status','npu_started','cleanup','error','error_type'] if k in controller}
print(json.dumps(dict(nodes=rows,controller=controller,read_only=True)))
'''.replace('NODE64', repr(node64))
record = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=70))
destination = Path('D:/project/moegaMoePod/benchMark测试/ep-mapping-20261216')
prior_path = destination / 'prior-ownership.json'
if prior_path.exists():
    prior = json.loads(prior_path.read_text(encoding='utf-8'))
    record['prior_urma'] = prior['controllers']
    record['prior_urma_v2_supervisor_tail'] = [row['tail'] for row in prior['nodes'][0]['supervisors'] if row['version']==2]
(destination / 'diagnose-v1.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved'] = str(destination / 'diagnose-v1.json')
print(json.dumps(record))
