"""Diagnose SIGTERM provenance; a captured signal does not make the benchmark pass."""
import base64
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

folder = Path(__file__).resolve().parent
attempt = subprocess.run([sys.executable, str(folder / "run_green.py")],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=1650)
# Exact output remains green-local; recover the structured controller receipt below.
save = Path("D:/project/moegaMoePod/benchMark测试/ep16-20261215-measure-v1")
(save / "cachepath-observed-attempt.stdout.log").write_text(attempt.stdout, encoding="utf-8")
(save / "cachepath-observed-attempt.stderr.log").write_text(attempt.stderr, encoding="utf-8")

node = '''import json,os,re
from pathlib import Path
i=int(os.environ['EP16_NODE']);root=Path('/dev/shm/ep16-cachepath-4abdd6b8-v2-node'+str(i))
row=dict(node=i)
p=root/'cachepath-run-v2-state.json'
row['state']=json.loads(p.read_text()) if p.exists() else dict(status='NOT_STARTED')
signals=[]
for p in sorted((root/'cachepath-run-v2').glob('rank*/sigterm-origin.log')):
 for line in p.read_text().splitlines():
  fields={k:int(v) for k,v in re.findall(r'(\\w+)=(-?\\d+)',line)}
  fields['rank']=p.parent.name
  sender=Path('/proc')/str(fields['sender_pid'])/'comm'
  try:fields['sender_comm']=sender.read_text().strip()
  except OSError:fields['sender_comm']=None
  signals.append(fields)
row['signal_count']=len(signals)
row['earliest_signals']=sorted(signals,key=lambda r:(r['seconds'],r['nanoseconds']))[:2]
files=sorted((root/'cachepath-run-v2').glob('rank*/progress.json'))
row['progress']=[dict(rank=p.parent.name,**json.loads(p.read_text())) for p in files][:8]
summaries=sorted((root/'cachepath-run-v2').glob('rank*/summary.json'))
row['completed_ranks']=len(summaries)
if summaries:row['summary']=json.loads(summaries[0].read_text())
row['measurement_rank_count']=len(list((root/'cachepath-run-v2').glob('rank*/measurement-summary.json')))
print(json.dumps(row))
'''
encoded = base64.b64encode(node.encode()).decode()
remote = '''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
encoded=SOURCE
root=Path('/dev/shm/ep16-controller-4abdd6b8-cachepath-run-v2')
p=root/'result.json'
control=json.loads(p.read_text()) if p.exists() else {}
def read(i):
 code="import base64;exec(base64.b64decode("+repr(encoded)+"))"
 command='docker exec -e EP16_NODE='+str(i)+' deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],capture_output=True,text=True,timeout=30)
 assert result.returncode==0,'Observed run evidence read failed on node '+str(i)
 row=json.loads(result.stdout)
 inspect="from pathlib import Path;import json;p=Path('/dev/shm/ep16-control-4abdd6b8-cachepath-run-v2-node"+str(i)+"/cleanup-start.json');print(p.read_text() if p.exists() else '{}')"
 checked=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),'python3 -c '+shlex.quote(inspect)],capture_output=True,text=True,timeout=15)
 if checked.returncode==0:row['cleanup_start']=json.loads(checked.stdout)
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,[0,1]))
print(json.dumps(dict(benchmark_status=control.get('status','NO_RESULT'),
 phase=control.get('phase'),cleanup=control.get('cleanup',[]),nodes=rows)))
'''.replace("SOURCE", repr(encoded))
record = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=65))
record["attempt_exit"] = attempt.returncode
record["purpose"] = "SIGTERM provenance and benchmark progress diagnostic"
(save / "cachepath-signal-observation.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
assert len(record["cleanup"]) == 2 and all(row["owned_remaining"] == 0 for row in record["cleanup"])
captured = any(row["signal_count"] for row in record["nodes"])
record["signal_observation"] = "CAPTURED" if captured else "NO_SIGNAL_CAPTURED"
assert record["benchmark_status"] == "PASS" or captured, "Neither benchmark completion nor SIGTERM evidence obtained"
for row in record["nodes"]:
    row["state"] = {k: v for k, v in row["state"].items() if k in ["status", "exit", "started", "ended"]}
    row["progress"] = [{k: v for k, v in p.items() if k != "time"} for p in row["progress"][:2]]
print(json.dumps(record))
