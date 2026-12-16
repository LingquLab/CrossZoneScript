"""Prepare both authorized modes on POD2, using existing tested native artifacts."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

folder = Path(__file__).resolve().parent
files = {"ep16/src/tests/ep16_send/" + name: (folder / "ep16" / name).read_text()
         for name in ["run.py", "model.py", "alignment.py", "compile.sh"]}
for name in ["runner.py", "model.py"]:
    files["ep32/src/" + name] = (folder.parent / "ep32_mem_probe" / name).read_text()
node64 = base64.b64encode((folder / "prepare_node.py").read_bytes()).decode()
export = '''import sys,tarfile
from pathlib import Path
root=Path('/dev/shm/ep32-memprobe-4abdd6b8-v1-node0')
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz') as archive:
 for name in ['perf.o','profile.o','launcher.so']:
  archive.add(root/name,arcname='ep32/'+name)
'''
remote = '''import base64,concurrent.futures,hashlib,io,json,shlex,subprocess,tarfile
from pathlib import Path
files=FILES
node64=NODE64
export64=EXPORT64
stage=Path('/dev/shm/ep-adaptive-pod2-4abdd6b8-v1');stage.mkdir(exist_ok=False)
command='docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -'
exported=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',command],input=base64.b64decode(export64),capture_output=True,timeout=45)
assert exported.returncode==0,'Prepared EP32 artifact read failed'
bundle=io.BytesIO()
with tarfile.open(fileobj=bundle,mode='w:gz') as output:
 with tarfile.open('/dev/shm/ep32-prepare-4abdd6b8-v1/package.tgz','r:gz') as source:
  for member in source:
   if member.name.startswith('src/'):member.name='ep16/'+member.name
   output.addfile(member,source.extractfile(member) if member.isfile() else None)
 with tarfile.open(fileobj=io.BytesIO(exported.stdout),mode='r:gz') as source:
  for member in source:output.addfile(member,source.extractfile(member) if member.isfile() else None)
payload=bundle.getvalue()
with (stage/'bundle.tgz').open('xb') as handle:handle.write(payload)
def prepare(i):
 code="import base64;exec(base64.b64decode("+repr(node64)+"))"
 command='docker exec -i deepep_test_zzy /usr/local/python3.12.16/bin/python3 -c '+shlex.quote(code)+' '+str(i)+' '+shlex.quote(json.dumps(files))
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(65+i),command],input=payload,capture_output=True,timeout=230)
 assert result.stdout.strip(),'No preparation receipt on host '+str(65+i)
 row=json.loads(result.stdout);row['remote_exit']=result.returncode
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(prepare,range(4)))
record=dict(nodes=rows,all_prepared=all(r['remote_exit']==0 and r['ready16'] and r['ready32'] for r in rows),
 bundle_sha256=hashlib.sha256(payload).hexdigest(),npu_started=False)
(stage/'prepared.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
'''.replace("FILES", repr(files)).replace("NODE64", repr(node64)).replace(
    "EXPORT64", repr(base64.b64encode(export.encode()).decode()))
result = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=310))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep-adaptive-pod2-20261216")
destination.mkdir(parents=True, exist_ok=True)
(destination / "prepared.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
for row in result["nodes"]:
    row.pop("source_sha256", None)
print(json.dumps(result))
sys.exit(0 if result["all_prepared"] else 1)
