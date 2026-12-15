"""Verify completed multi-port measurements and read shutdown evidence only."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump
node = '''import json,os,re
from pathlib import Path
i=int(os.environ['EP16_NODE']);root=Path('/dev/shm/ep16-ipcpath-4abdd6b8-v2-node'+str(i))
state=json.loads((root/'ipcpath-run-v2-state.json').read_text())
files=sorted((root/'ipcpath-run-v2').glob('rank*/summary.json'))
assert len(files)==8
rows=[json.loads(p.read_text()) for p in files]
assert all(r==rows[0] and len(r)==4 for r in rows)
for case in rows[0]:
 assert case['mode']=='ipc_multi_port' and case['samples']==10 and case['status']=='PASS'
 name=case['mode']+'-peer%d-senders%d.json'%(case['peer'],case['senders'])
 for folder in [p.parent for p in files]:
  samples=json.loads((folder/name).read_text())
  assert len(samples)==10 and all(s['valid'] and s['global_us']>0 for s in samples)
text=(root/'logs/ipcpath-run-v2.log').read_text(errors='replace')
selected=[line[:300] for line in text.splitlines() if re.search(r'time.?out|SIGTERM|death signal|sending process|Error:|error:|exitcode',line,re.I)]
print(json.dumps(dict(node=i,rank_count=8,measurements=rows[0],process_exit=state['exit'],
 elapsed_seconds=round(state['ended']-state['started'],3),shutdown_lines=selected[:6])))
'''
encoded = base64.b64encode(node.encode()).decode()
remote = '''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
encoded=SOURCE
control=json.loads(Path('/dev/shm/ep16-controller-4abdd6b8-ipcpath-run-v2/result.json').read_text())
assert control['status']=='NOT_PASS' and all(r['owned_remaining']==0 for r in control['cleanup'])
def read(i):
 code="import base64;exec(base64.b64decode("+repr(encoded)+"))"
 command='docker exec -e EP16_NODE='+str(i)+' deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],capture_output=True,text=True,timeout=30)
 assert r.returncode==0,'IPC completion verification failed on node '+str(i)
 return json.loads(r.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,[0,1]))
assert rows[0]['measurements']==rows[1]['measurements']
print(json.dumps(dict(status='MEASUREMENTS_VERIFIED_PROCESS_NOT_PASS',verified_ranks=16,
 measurements=rows[0]['measurements'],processes=[{k:v for k,v in row.items() if k!='measurements'} for row in rows],
 cleanup=control['cleanup'],performance_contended=control.get('performance_contended'))))
'''.replace("SOURCE", repr(encoded))
record = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=50))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep16-20261215-measure-v1/ipcpath-run-v2-measurements-verified.json")
destination.write_text(json.dumps(record, indent=2), encoding="utf-8")
print(json.dumps(record))
