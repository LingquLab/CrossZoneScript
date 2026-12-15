"""Read both failed probe iterations and partial controls; do not replay work."""
import base64
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

saved = {}
for parent in Path(__file__).resolve().parents:
    if parent.name == "4abdd6b8-28d3-419a-b8e3-f58c6e66f687":
        execution = parent / "runs/ep16-ipcpath-probe/2/execution"
        for name in ["stdout.log", "stderr.log"]:
            path = execution / name
            if path.is_file():
                text = path.read_text(errors="replace")
                saved[name] = dict(bytes=path.stat().st_size,
                    errors=[line[:500] for line in text.splitlines() if re.match(
                        r"^(?:RuntimeError|ValueError|AssertionError|NameError|TypeError|SyntaxError|FileExistsError|FileNotFoundError):", line)][-3:])
        break

node = '''import json,os,re
from pathlib import Path
i=int(os.environ['EP16_NODE']);records=[]
for version in [1,2]:
 root=Path('/dev/shm/ep16-ipcpath-4abdd6b8-v'+str(version)+'-node'+str(i))
 run='ipcpath-run-v'+str(version)
 row=dict(version=version,node=i,root_exists=root.exists())
 for name in ['prepare.json',run+'-state.json']:
  p=root/name
  if p.exists():
   data=json.loads(p.read_text());row[name]={k:data[k] for k in ['compile_exit','errors','status','exit','run_id'] if k in data}
 files=sorted((root/run).glob('rank*/partial-summary.json'))
 rows=[json.loads(p.read_text()) for p in files]
 row['partial_rank_count']=len(rows)
 row['partial_case_counts']=[len(r) for r in rows]
 row['summaries_identical']=all(r==rows[0] for r in rows) if rows else None
 if i==0 and rows:row['completed_controls']=rows[0]
 failures=sorted((root/run).glob('rank*/failure.json'))
 if failures:row['failure']=json.loads(failures[0].read_text())
 row['summary_count']=len(list((root/run).glob('rank*/summary.json')))
 for name in ['ipc-build.log',run+'.log']:
  p=root/'logs'/name
  if p.exists():
   with p.open('rb') as stream:
    stream.seek(max(0,p.stat().st_size-10000));text=stream.read().decode('utf-8',errors='replace')
   row[name]=dict(bytes=p.stat().st_size,errors=[line[:300] for line in text.splitlines() if re.search(r'error:|Error:|Exception:|AssertionError|failed',line)][-2:])
 records.append(row)
print(json.dumps(records))
'''
encoded = base64.b64encode(node.encode()).decode()
remote = '''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
encoded=SOURCE
def read(i):
 code="import base64;exec(base64.b64decode("+repr(encoded)+"))"
 command='docker exec -e EP16_NODE='+str(i)+' deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],capture_output=True,text=True,timeout=30)
 assert result.returncode==0,'IPC diagnostic read failed on node '+str(i)
 return json.loads(result.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,[0,1]))
controllers={}
for version in [1,2]:
 root=Path('/dev/shm/ep16-controller-4abdd6b8-ipcpath-run-v'+str(version))
 p=root/'result.json'
 if not p.exists():p=root/'status.json'
 if p.exists():
  data=json.loads(p.read_text());controllers[str(version)]={k:data[k] for k in ['phase','status','npu_started','error','cleanup'] if k in data}
print(json.dumps(dict(nodes=rows,controllers=controllers)))
'''.replace("SOURCE", repr(encoded))
record = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=50))
record["saved_execution"] = saved
record["read_only"] = True
destination = Path("D:/project/moegaMoePod/benchMark测试/ep16-20261215-measure-v1/ipcpath-v2-diagnostic.json")
destination.write_text(json.dumps(record, indent=2), encoding="utf-8")
print(json.dumps(record))
