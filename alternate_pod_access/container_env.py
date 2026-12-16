"""Inspect the named test containers on the alternative PODs, with no NPU setup."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

probe = '''import json,os,platform,shutil,subprocess
from pathlib import Path
row=dict(arch=platform.machine())
paths=[shutil.which('python3'),'/usr/local/python3.12.13/bin/python3','/usr/local/bin/python3','/usr/bin/python3']
seen=set();interpreters=[]
code="import json,sys;from importlib import metadata;names=['torch','torch_npu','numpy'];found={d.metadata['Name'].lower().replace('-','_'):d.version for d in metadata.distributions()};print(json.dumps(dict(python=sys.version.split()[0],executable=sys.executable,packages={n:found.get(n) for n in names})))"
for name in paths:
 if not name or not Path(name).is_file():continue
 resolved=str(Path(name).resolve())
 if resolved in seen:continue
 seen.add(resolved)
 try:
  result=subprocess.run([name,'-c',code],capture_output=True,text=True,timeout=12)
  entry=json.loads(result.stdout) if result.returncode==0 else dict(path=name,exit=result.returncode)
  interpreters.append(entry)
 except subprocess.TimeoutExpired:interpreters.append(dict(path=name,error='timeout'))
row['interpreters']=interpreters
row['cann_roots']=[str(p) for p in Path('/usr/local/Ascend').glob('*') if p.is_dir()]
row['sdk_latest']=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve())
row['device_nodes']=[i for i in range(8) if Path('/dev/davinci'+str(i)).exists()]
row['tools']={n:shutil.which(n) for n in ['g++','gcc','bash','readelf']}
row['shm_free_bytes']=shutil.disk_usage('/dev/shm').free
print(json.dumps(row))
'''
remote = '''import base64,concurrent.futures,json,shlex,subprocess
probe64=PROBE64
targets=[('7.248.102.'+str(i),2222 if i==53 else 22) for i in [53,54,55,56,65,66,67,68]]
def query(target):
 host,port=target
 code="import base64;exec(base64.b64decode("+repr(probe64)+"))"
 inner="import subprocess,json;inspect=subprocess.run(['docker','inspect','--format','{{.HostConfig.NetworkMode}}','deepep_test_zzy'],capture_output=True,text=True,timeout=5);result=subprocess.run(['docker','exec','deepep_test_zzy','python3','-c',"+repr(code)+"],capture_output=True,text=True,timeout=60);row=json.loads(result.stdout) if result.returncode==0 else dict(container_probe_exit=result.returncode);row['network_mode']=inspect.stdout.strip();print(json.dumps(row))"
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(port),'root@'+host,'python3 -c '+shlex.quote(inner)],capture_output=True,text=True,timeout=70)
 row=json.loads(result.stdout) if result.returncode==0 else dict(query_exit=result.returncode)
 row.update(host=host,port=port,container='deepep_test_zzy')
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(query,targets))
print(json.dumps(dict(read_only=True,npu_started=False,hosts=rows)))
'''.replace("PROBE64", repr(base64.b64encode(probe.encode()).decode()))
result = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=95))
destination = Path("D:/project/moegaMoePod/benchMark测试/alternate-pod-container-environments.json")
destination.write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result))
