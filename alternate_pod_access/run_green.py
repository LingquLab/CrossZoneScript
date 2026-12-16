"""Read-only jump-host access check for the two alternative four-host PODs."""
import base64
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

folder = Path(__file__).resolve().parent
inventory = json.loads((folder / "env_list.json").read_text())
metadata64 = base64.b64encode((folder / "host_metadata.py").read_bytes()).decode()
checker64 = base64.b64encode((folder.parent / "ep16_access/check_npu_status.py").read_bytes()).decode()
remote = '''import base64,concurrent.futures,json,shlex,subprocess,sys,types
inventory=INVENTORY
metadata64=METADATA64
checker64=CHECKER64
def metadata(environment):
 host=environment['host'];first=environment.get('port',22)
 ports=[2222] if host.endswith('.53') else [first,22 if first==2222 else 2222]
 attempts=[]
 for port in ports:
  code="import base64;exec(base64.b64decode("+repr(metadata64)+"))"
  command='python3 -c '+shlex.quote(code)
  try:
   result=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-o','ConnectionAttempts=1',
    '-o','StrictHostKeyChecking=accept-new','-p',str(port),'root@'+host,command],capture_output=True,text=True,timeout=40)
  except subprocess.TimeoutExpired:
   attempts.append(dict(port=port,error='command_timeout'));continue
  if result.returncode==0:
   row=json.loads(result.stdout);row.update(host=host,port=port,attempts=attempts)
   return row
  error=result.stderr.lower()
  reason=('authentication_denied' if 'permission denied' in error else
          'connection_timeout' if 'timed out' in error else
          'connection_refused' if 'connection refused' in error else
          'host_key_changed' if 'host key verification failed' in error or 'remote host identification has changed' in error else
          'ssh_failed' if result.returncode==255 else 'metadata_command_failed')
  attempts.append(dict(port=port,exit=result.returncode,error=reason))
  if result.returncode!=255:
   return dict(host=host,port=port,ssh_accessible=True,metadata_error=reason,attempts=attempts)
 return dict(host=host,port=first,ssh_accessible=False,attempts=attempts)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
 rows=list(pool.map(metadata,inventory['environments']))
checker=types.ModuleType('alternate_pod_status');sys.modules[checker.__name__]=checker
exec(compile(base64.b64decode(checker64),'npu_status_checker','exec'),checker.__dict__)
checker.REMOTE_PROBE='export TMPDIR=/dev/shm\\nexport PATH=/usr/local/sbin:$PATH\\n'+checker.REMOTE_PROBE
selected=dict(version=1,defaults=inventory['defaults'],environments=[dict(name=e['name'],host=e['host'],port=row['port'])
 for e,row in zip(inventory['environments'],rows)])
usage=checker.check_targets(checker.parse_config_data(selected),8)
for row,state in zip(rows,usage['environments']):
 row['occupancy']=state['status']
 for name in ['idle','busy','unknown']:row[name+'_devices']=[d['id'] for d in state['devices'] if d['state']==name]
 if 'error' in state:row['occupancy_error']=state['error']['code']
 row['container_healthy_devices']=len([d for d in row.get('container',{}).get('devices',[]) if d['health']=='OK'])
 row.get('container',{}).pop('devices',None)
assert len(rows)==8 and usage['summary']['devices']==64
print(json.dumps(dict(checked_at=usage['checked_at'],jump_accessible=True,read_only=True,
 benchmark_started=False,summary=usage['summary'],hosts=rows)))
'''.replace("INVENTORY", repr(inventory)).replace("METADATA64", repr(metadata64)).replace("CHECKER64", repr(checker64))
result = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=115))
destination = Path("D:/project/moegaMoePod/benchMark测试") / (
    "alternate-pod-access-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + ".json")
destination.write_text(json.dumps(result, indent=2), encoding="utf-8")
result["evidence_saved"] = str(destination)
print(json.dumps(result))
