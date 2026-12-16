"""Recover failed run evidence without building, launching or cleaning processes."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ep16_smoke'))
from auth import run_jump

node64 = base64.b64encode((Path(__file__).parent / 'diagnose_node.py').read_bytes()).decode()
remote = '''import base64,concurrent.futures,json,shlex,subprocess
from pathlib import Path
node64=NODE64
def read_node(i):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 command='docker exec deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)+' '+str(i)
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],capture_output=True,text=True,timeout=35)
 assert r.returncode==0,'Diagnostic reader failed on node '+str(i)
 return json.loads(r.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
 rows=list(pool.map(read_node,range(4)))
controller=Path('/dev/shm/ep32-controller-4abdd6b8-urma-v1/result.json')
record=json.loads(controller.read_text()) if controller.exists() else dict(status='NO_RESULT')
record={k:record[k] for k in ['phase','status','npu_started','error','cleanup','interference_observed','latest_interference'] if k in record}
print(json.dumps(dict(nodes=rows,controller=record,read_only=True,npu_started=False)))
'''.replace('NODE64', repr(node64))
record = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=70))
destination = Path('D:/project/moegaMoePod/benchMark测试/ep32-urmaprobe-20261216')
destination.mkdir(parents=True, exist_ok=True)
(destination / 'diagnose-startup-v1.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
record['evidence_saved'] = str(destination / 'diagnose-startup-v1.json')
print(json.dumps(record))
