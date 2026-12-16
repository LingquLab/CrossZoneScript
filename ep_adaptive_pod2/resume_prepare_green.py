"""Complete existing preparation with the actual CANN SDK; never re-extract."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump
folder = Path(__file__).resolve().parent
files = {name: (folder.parent / "ep32_mem_probe" / name).read_text() for name in ["kernel.asc", "launcher.cpp"]}
node64 = base64.b64encode((folder / "resume_prepare_node.py").read_bytes()).decode()
remote = '''import base64,concurrent.futures,json,shlex,subprocess
from pathlib import Path
node64=NODE64
files=FILES
stage=Path('/dev/shm/ep-adaptive-pod2-4abdd6b8-v1')
assert stage.is_dir() and not (stage/'prepared.json').exists()
def prepare(i):
 code="import base64;exec(base64.b64decode("+repr(node64)+"))"
 command='docker exec -i deepep_test_zzy /usr/local/python3.12.16/bin/python3 -c '+shlex.quote(code)+' '+str(i)
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(65+i),command],input=json.dumps(files),capture_output=True,text=True,timeout=260)
 (stage/('resume-node'+str(i)+'.stdout.log')).write_text(result.stdout)
 (stage/('resume-node'+str(i)+'.stderr.log')).write_text(result.stderr)
 assert result.stdout.strip(),'No SDK preflight receipt on host '+str(65+i)
 row=json.loads(result.stdout);row['remote_exit']=result.returncode
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(prepare,range(4)))
record=dict(nodes=rows,all_prepared=all(r['remote_exit']==0 and r['ready16'] and r['ready32'] for r in rows),npu_started=False)
(stage/'prepared.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
'''.replace("NODE64", repr(node64)).replace("FILES", repr(files))
result = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=290))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep-adaptive-pod2-20261216")
(destination / "prepared.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result))
sys.exit(0 if result["all_prepared"] else 1)
