"""Recover the last compatibility failure and refresh already-prepared POD resources."""
import base64
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump
node = '''import json
from pathlib import Path
import os
i=int(os.environ['EP_PREP_NODE']);root=Path('/tmp')/('ep-bandwidth-4abdd6b8-pod2-v1-node'+str(i))
row=dict(node=i,host='7.248.102.'+str(65+i))
p=root/'prepare.json'
if p.exists():
 data=json.loads(p.read_text());row['state']={k:data[k] for k in ['preflight_exit','ready16','ready32','errors','compiler_environment'] if k in data}
log=root/'ep16/logs/compat-v4.log'
if log.exists():
 lines=log.read_text(errors='replace').splitlines()
 selected=[s[:400] for s in lines if any(k in s for k in ['error:','Error:','not found','No such file','GLIBCXX'])]
 row['log']=dict(bytes=log.stat().st_size,first_errors=selected[:4],last_errors=selected[-2:])
row['installed_cxx_versions']=[p.name for p in Path('/usr/include/c++').glob('*') if p.is_dir()]
row['sdk_patch_entries']=[p.name for p in Path('/usr/local/Ascend/cann-9.3.0.P257').glob('*')][:12]
print(json.dumps(row))
'''
remote = '''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
encoded=SOURCE
def read(i):
 code="import base64;exec(base64.b64decode("+repr(encoded)+"))"
 command='docker exec -e EP_PREP_NODE='+str(i)+' deepep_test_zzy /usr/local/python3.12.16/bin/python3 -c '+shlex.quote(code)
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(65+i),command],capture_output=True,text=True,timeout=25)
 assert result.returncode==0,'Compatibility result read failed'
 return json.loads(result.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(read,range(4)))
stage=Path('/dev/shm/ep-adaptive-pod2-4abdd6b8-v1')
errors={}
for name in ['compat-v4-node0.stderr.log']:
 path=stage/name
 if path.exists():errors[name]=path.read_text(errors='replace').splitlines()[-6:]
print(json.dumps(dict(read_only=True,npu_started=False,nodes=rows,saved_errors=errors)))
'''.replace("SOURCE", repr(base64.b64encode(node.encode()).decode()))
record = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=45))
script = Path(__file__).resolve().parents[1] / "ep16_access/run_green.py"
check = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=90)
assert check.returncode == 0, "Original POD access query failed"
access = json.loads(check.stdout)
record["original_pod"] = dict(checked_at=access.get("checked_at"), summary=access.get("summary"),
    hosts=[dict(host=r["host"], ssh_accessible=r.get("ssh_accessible"),
                occupancy=r.get("occupancy"), idle_devices=r.get("idle_devices"),
                unknown_devices=r.get("unknown_devices")) for r in access.get("hosts", [])])
destination = Path("D:/project/moegaMoePod/benchMark测试/ep-adaptive-pod2-20261216/compat-v4-diagnostic.json")
destination.write_text(json.dumps(record, indent=2), encoding="utf-8")
print(json.dumps(record))
