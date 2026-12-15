"""Read cache-probe evidence and shutdown stacks, without launching any workload."""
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
        root = parent / "runs/ep16-cachepath-probe/1/execution"
        for name in ["stdout.log", "stderr.log"]:
            path = root / name
            if path.is_file():
                text = path.read_text(errors="replace")
                saved[name] = dict(bytes=path.stat().st_size,
                    errors=[line[:500] for line in text.splitlines() if re.match(
                        r"^(?:RuntimeError|ValueError|AssertionError|NameError|TypeError|SyntaxError|FileExistsError|FileNotFoundError):", line)][-3:])
        break

node = '''import json,os,re
from pathlib import Path
i=int(os.environ['EP16_NODE']);root=Path('/dev/shm/ep16-cachepath-4abdd6b8-v1-node'+str(i))
row=dict(node=i,root_exists=root.exists())
state=root/'cachepath-run-v1-state.json'
if state.exists():
 data=json.loads(state.read_text());row['state']={k:data[k] for k in ['status','exit','started','ended'] if k in data}
files=sorted((root/'cachepath-run-v1').glob('rank*/measurement-summary.json'))
row['measurement_rank_count']=len(files)
if files and i==0:row['measurements']=json.loads(files[0].read_text())
row['completed_rank_count']=len(list((root/'cachepath-run-v1').glob('rank*/summary.json')))
shutdown=sorted((root/'cachepath-run-v1').glob('rank*/shutdown.json'))
row['shutdown_stages']=[json.loads(p.read_text()) for p in shutdown]
stacks=sorted((root/'cachepath-run-v1').glob('rank*/shutdown-stack.log'))
row['shutdown_stacks']=[p.read_text(errors='replace').splitlines()[:9] for p in stacks if p.stat().st_size][:2]
log=root/'logs/cachepath-run-v1.log'
if log.exists():
 text=log.read_text(errors='replace');row['log_bytes']=log.stat().st_size
 lines=[line[:450] for line in text.splitlines() if re.search(r'time.?out|SIGTERM|death signal|sending process|Error:|error:|failed|exitcode',line,re.I)]
 row['diagnostic_lines']=lines[:7]
 row['traceback_frames']=[line.strip()[:250] for line in text.splitlines() if re.search(r'File "',line)][:5]
print(json.dumps(row))
'''
encoded = base64.b64encode(node.encode()).decode()
remote = '''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
encoded=SOURCE
def read(i):
 code="import base64;exec(base64.b64decode("+repr(encoded)+"))"
 command='docker exec -e EP16_NODE='+str(i)+' deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],capture_output=True,text=True,timeout=30)
 assert result.returncode==0,'Cache diagnostic read failed on node '+str(i)
 return json.loads(result.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,[0,1]))
controller={}
root=Path('/dev/shm/ep16-controller-4abdd6b8-cachepath-run-v1')
for name in ['status.json','result.json']:
 path=root/name
 if path.exists():
  data=json.loads(path.read_text());controller[name]={k:data[k] for k in ['phase','status','npu_started','error','cleanup'] if k in data}
print(json.dumps(dict(nodes=rows,controller=controller)))
'''.replace("SOURCE", repr(encoded))
record = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=50))
record["saved_execution"] = saved
record["read_only"] = True
destination = Path("D:/project/moegaMoePod/benchMark测试/ep16-20261215-measure-v1/cachepath-v1-diagnostic.json")
destination.write_text(json.dumps(record, indent=2), encoding="utf-8")
print(json.dumps(record))
