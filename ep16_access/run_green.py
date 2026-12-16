"""One-shot access/occupancy query of the original POD; never resume benchmarks."""
import base64
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

folder = Path(__file__).resolve().parent
checker64 = base64.b64encode((folder / "check_npu_status.py").read_bytes()).decode()
metadata64 = base64.b64encode((folder / "host_metadata.py").read_bytes()).decode()
inventory = json.loads((folder / "env_list.json").read_text())
remote = '''import base64,concurrent.futures,json,shlex,subprocess,sys,types
checker64=CHECKER64
metadata64=METADATA64
inventory=INVENTORY
checker=types.ModuleType('ep16_access_checker');sys.modules[checker.__name__]=checker
exec(compile(base64.b64decode(checker64),'npu_status_checker','exec'),checker.__dict__)
checker.REMOTE_PROBE='export TMPDIR=/dev/shm\\nexport PATH=/usr/local/sbin:$PATH\\n'+checker.REMOTE_PROBE
targets=checker.parse_config_data(inventory)
def metadata(target):
 code="import base64;exec(base64.b64decode("+repr(metadata64)+"))"
 command='python3 -c '+shlex.quote(code)
 try:
  result=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-o','StrictHostKeyChecking=accept-new','root@'+target.host,command],capture_output=True,text=True,timeout=25)
  if result.returncode==0:return json.loads(result.stdout)
  return dict(ssh_accessible=result.returncode!=255,metadata_probe_exit=result.returncode)
 except subprocess.TimeoutExpired:return dict(ssh_accessible=None,error='ssh_command_timeout')
def all_metadata():
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:return list(pool.map(metadata,targets))
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 occupancy_future=pool.submit(checker.check_targets,targets,8)
 metadata_future=pool.submit(all_metadata)
 occupancy=occupancy_future.result();metadata_rows=metadata_future.result()
rows=[]
for target,usage,meta in zip(targets,occupancy['environments'],metadata_rows):
 row=dict(host=target.host,**meta,occupancy=usage['status'])
 for state in ['idle','busy','unknown']:row[state+'_devices']=[d['id'] for d in usage['devices'] if d['state']==state]
 if 'error' in usage:row['occupancy_error']=usage['error']['code']
 rows.append(row)
assert len(rows)==8 and occupancy['summary']['devices']==64
print(json.dumps(dict(checked_at=occupancy['checked_at'],jump_accessible=True,read_only=True,
 benchmark_started=False,summary=occupancy['summary'],hosts=rows)))
'''.replace("CHECKER64", repr(checker64)).replace("METADATA64", repr(metadata64)).replace("INVENTORY", repr(inventory))
try:
    result = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=65))
except RuntimeError as exc:
    text = str(exc).lower()
    if "permission denied" in text:
        reason = "jump_authentication_denied"
    elif "timed out" in text or "connection refused" in text or "no route" in text:
        reason = "jump_connection_failed"
    else:
        raise
    result = dict(jump_accessible=False,reason=reason,npu_access="INDETERMINATE",benchmark_started=False)
destination = Path("D:/project/moegaMoePod/benchMark测试") / (
    "npu-access-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + ".json")
destination.parent.mkdir(parents=True, exist_ok=True)
destination.write_text(json.dumps(result, indent=2), encoding="utf-8")
result["evidence_saved"] = str(destination)
print(json.dumps(result))
