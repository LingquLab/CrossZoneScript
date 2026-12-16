"""Read partial preparation state only; no extraction, build, or NPU initialization."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump
node = '''import hashlib,json,os,shutil
from pathlib import Path
i=int(os.environ['EP_PREP_NODE'])
row=dict(node=i,host='7.248.102.'+str(65+i),read_only=True)
row['storage']={str(p):dict(free=shutil.disk_usage(p).free) for p in [Path('/tmp'),Path('/workspace')] if p.is_dir()}
row['sdk']={str(p):p.is_file() for p in [Path('/usr/local/Ascend/cann-9.3.0.P257/set_env.sh'),Path('/usr/local/Ascend/cann-9.3.0/set_env.sh'),Path('/usr/local/Ascend/ascend-toolkit/latest/set_env.sh')]}
row['roots']=[]
for parent in ['/tmp','/workspace']:
 root=Path(parent)/('ep-bandwidth-4abdd6b8-pod2-v1-node'+str(i))
 record=dict(root=str(root),exists=root.exists())
 if root.exists():
  record['children']=[p.name for p in root.iterdir()]
  for mode in ['ep16','ep32']:
   header=root/mode/'src/deep_gemm/include/deep_gemm/ep16_send.hpp'
   if header.exists():record[mode+'_header_sha256']=hashlib.sha256(header.read_bytes()).hexdigest()
  record['compat_directory_exists']=(root/'gcc12-device-headers').exists()
  record['compat_contract_exists']=(root/'gcc12-device-headers/contract.json').exists()
  for name in ['prepare.log','resume-v2.log','compat-v3.log','compat-v4.log']:
   log=root/'ep16/logs'/name
   if log.exists():record[name]=dict(bytes=log.stat().st_size,errors=[line[:450] for line in log.read_text(errors='replace').splitlines() if any(key in line for key in ['error:','Error:','not found','No such file','GLIBCXX'])][-5:])
  result=root/'prepare.json'
  if result.exists():record['receipt']=json.loads(result.read_text())
 row['roots'].append(record)
active=[]
for pid in Path('/proc').iterdir():
 if not pid.name.isdigit():continue
 try:
  cwd=str((pid/'cwd').resolve())
  if 'ep-bandwidth-4abdd6b8-pod2-v1-node'+str(i) in cwd:
   active.append(dict(pid=int(pid.name),comm=(pid/'comm').read_text().strip()))
 except OSError:pass
row['active_preparation_processes']=active
print(json.dumps(row))
'''
encoded = base64.b64encode(node.encode()).decode()
remote = '''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
encoded=SOURCE
def read(i):
 code="import base64;exec(base64.b64decode("+repr(encoded)+"))"
 command='docker exec -e EP_PREP_NODE='+str(i)+' deepep_test_zzy /usr/local/python3.12.16/bin/python3 -c '+shlex.quote(code)
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(65+i),command],capture_output=True,text=True,timeout=30)
 assert result.returncode==0,'Preparation evidence query failed on host '+str(65+i)
 return json.loads(result.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(read,range(4)))
saved={}
stage=Path('/dev/shm/ep-adaptive-pod2-4abdd6b8-v1')
for name in ['compat-node0.stderr.log','resume-node0.stderr.log']:
 p=stage/name
 if p.exists():saved[name]=p.read_text(errors='replace').splitlines()[-6:]
print(json.dumps(dict(nodes=rows,saved_errors=saved)))
'''.replace("SOURCE", repr(encoded))
result = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=50))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep-adaptive-pod2-20261216")
destination.mkdir(parents=True, exist_ok=True)
(destination / "prepare-diagnostic.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(dict(read_only=True,npu_started=False,**result)))
