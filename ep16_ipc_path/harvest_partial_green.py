"""Verify all saved completed controls from the interrupted run before new work."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

node = '''import json,os
from pathlib import Path
i=int(os.environ['EP16_NODE'])
root=Path('/dev/shm/ep16-ipcpath-4abdd6b8-v1-node'+str(i))
state=json.loads((root/'ipcpath-run-v1-state.json').read_text())
assert state['status']=='EXITED' and state['exit']==1
files=sorted((root/'ipcpath-run-v1').glob('rank*/partial-summary.json'))
assert len(files)==8
rows=[json.loads(p.read_text()) for p in files]
assert all(len(r)==7 for r in rows)
assert all(r==rows[0] for r in rows)
assert all(r['status']=='PASS' and r['samples']==10 for r in rows[0])
assert [r['mode'] for r in rows[0]]==['hccl']*4+['ipc_default']*3
for case in rows[0]:
 name=case['mode']+'-peer%d-senders%d.json'%(case['peer'],case['senders'])
 for folder in [p.parent for p in files]:
  samples=json.loads((folder/name).read_text())
  assert len(samples)==10 and all(s['valid'] and s['global_us']>0 for s in samples)
print(json.dumps(dict(node=i,rank_count=8,completed_controls=rows[0])))
'''
encoded = base64.b64encode(node.encode()).decode()
remote = '''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
encoded=SOURCE
control=json.loads(Path('/dev/shm/ep16-controller-4abdd6b8-ipcpath-run-v1/result.json').read_text())
assert control['status']=='NOT_PASS' and all(row['owned_remaining']==0 for row in control['cleanup'])
def read(i):
 code="import base64;exec(base64.b64decode("+repr(encoded)+"))"
 command='docker exec -e EP16_NODE='+str(i)+' deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],capture_output=True,text=True,timeout=30)
 assert result.returncode==0,'Partial verification failed on node '+str(i)
 return json.loads(result.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,[0,1]))
assert rows[0]['completed_controls']==rows[1]['completed_controls']
print(json.dumps(dict(status='PARTIAL_7_OF_12_CLOCK_TIMEOUT',verified_ranks=16,
 completed_controls=rows[0]['completed_controls'],cleanup=control['cleanup'],
 interference_observed=control.get('interference_observed',False))))
'''.replace("SOURCE", repr(encoded))
record = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=50))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep16-20261215-measure-v1/ipcpath-run-v1-partial.json")
destination.write_text(json.dumps(record, indent=2), encoding="utf-8")
print(json.dumps(record))
