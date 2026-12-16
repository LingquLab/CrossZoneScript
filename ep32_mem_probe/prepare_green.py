"""Distribute the tested native communication package and compile four CPU builds."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

folder = Path(__file__).resolve().parent
files = {name: (folder / name).read_text() for name in ["runner.py", "model.py", "kernel.asc", "launcher.cpp"]}
node64 = base64.b64encode((folder / "prepare_node.py").read_bytes()).decode()
metadata64 = base64.b64encode((folder.parent / "ep16_access/host_metadata.py").read_bytes()).decode()
checker64 = base64.b64encode((folder.parent / "ep16_access/check_npu_status.py").read_bytes()).decode()
export = '''import io,json,tarfile
from pathlib import Path
import sys
base=Path('/dev/shm/ep16-send-4abdd6b8-v1-node0')
assert (base/'revision.txt').read_text().strip()=='45eeffdc144a182250ca12b277b474cebe62fed2'
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz') as archive:
 for name in ['src/deep_gemm','site/tilexr','site/tilexr-0.3.0.dist-info']:
  path=base/name
  assert path.is_dir()
  archive.add(path,arcname=name,filter=lambda entry:None if '__pycache__' in entry.name else entry)
'''
remote = '''import base64,concurrent.futures,hashlib,json,shlex,subprocess,sys,types
from pathlib import Path
node64=NODE64
files=FILES
export64=EXPORT64
metadata64=METADATA64
checker64=CHECKER64
stage=Path('/dev/shm/ep32-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
def access(i):
 code="import base64;exec(base64.b64decode("+repr(metadata64)+"))"
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),'python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=25)
 row=json.loads(result.stdout) if result.returncode==0 else dict(ssh_accessible=False,ssh_exit=result.returncode)
 row['host']='7.248.102.'+str(57+i)
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:access_rows=list(pool.map(access,range(4)))
(stage/'access.json').write_text(json.dumps(access_rows,indent=2))
assert all(r.get('ssh_accessible') and r.get('container_probe_exit')==0 for r in access_rows),'Target SSH/container access failed'
checker=types.ModuleType('ep32_status');sys.modules[checker.__name__]=checker
exec(compile(base64.b64decode(checker64),'npu_status','exec'),checker.__dict__)
checker.REMOTE_PROBE='export TMPDIR=/dev/shm\\nexport PATH=/usr/local/sbin:$PATH\\n'+checker.REMOTE_PROBE
inventory=dict(version=1,defaults=dict(user='root',devices=list(range(8)),probe_timeout_seconds=15),
 environments=[dict(name='node'+str(i),host='7.248.102.'+str(57+i)) for i in range(4)])
occupancy=checker.check_targets(checker.parse_config_data(inventory),4)
(stage/'occupancy.json').write_text(json.dumps(occupancy,indent=2))
command='docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -'
archive=stage/'package.tgz'
with archive.open('xb') as output:
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',command],input=base64.b64decode(export64),stdout=output,stderr=subprocess.PIPE,timeout=80)
assert result.returncode==0,'Native baseline export failed'
payload=archive.read_bytes()
def prepare(i):
 code="import base64;exec(base64.b64decode("+repr(node64)+"))"
 command='docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)+' '+str(i)+' '+shlex.quote(json.dumps(files))
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],input=payload,capture_output=True,timeout=230)
 assert result.stdout.strip(),'No preparation result on node '+str(i)
 row=json.loads(result.stdout);row['remote_exit']=result.returncode
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(prepare,range(4)))
record=dict(nodes=rows,archive_sha256=hashlib.sha256(payload).hexdigest(),npu_started=False,
 all_prepared=all(r['remote_exit']==0 and r['build_exit']==0 for r in rows),
 checked_at=occupancy['checked_at'],occupancy=occupancy['summary'],access=access_rows)
(stage/'result.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
'''.replace("NODE64", repr(node64)).replace("FILES", repr(files)).replace(
    "EXPORT64", repr(base64.b64encode(export.encode()).decode())).replace(
    "METADATA64", repr(metadata64)).replace("CHECKER64", repr(checker64))
record = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=340))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep32-memprobe-20261216")
destination.mkdir(parents=True, exist_ok=True)
(destination / "prepare.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
for row in record["nodes"]:
    row.pop("source_sha256", None)
print(json.dumps(record))
sys.exit(0 if record["all_prepared"] else 1)
