import json
from pathlib import Path
from auth import run_jump

node_code=(Path(__file__).parent/'node_run.py').read_text()
remote=r'''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
run_id='dispatch-full-9deb-babd8e0-abba-v1'
control=Path('/dev/shm/dispatch-full-control-9deb6eb9')
control.mkdir(exist_ok=True)
(control/(run_id+'-user-paused.json')).write_text(json.dumps(dict(paused=True,resume_authorized=False)))
code=r"""import json,os,signal,time
from pathlib import Path
run_id='dispatch-full-9deb-babd8e0-abba-v1'
task='/dev/shm/dispatch-full-babd8e0-9deb6eb9'
audit=Path('/dev/shm/dispatch-full-host-9deb6eb9')/run_id
audit.mkdir(parents=True,exist_ok=True)
prior=json.loads((audit/'status.json').read_text()) if (audit/'status.json').is_file() else {}
(audit/'cancel').touch()
try:
 with (audit/'started.json').open('x') as f:json.dump(dict(paused=True,resume_authorized=False,npu_started=False),f)
except FileExistsError:pass
tag=b'DISPATCH_FULL_RUN_ID='+run_id.encode()
root_tag=b'DISPATCH_FULL_TASK_ROOT='+task.encode()
expected=NODE_CODE
def owned():
 out={}
 for p in Path('/proc').glob('[0-9]*'):
  try:
   env=(p/'environ').read_bytes().split(b'\0');args=(p/'cmdline').read_bytes().split(b'\0')
   worker=tag in env and root_tag in env
   supervisor=expected.encode() in args and run_id.encode() in expected.encode() and task.encode() in expected.encode()
   if worker or supervisor:out[int(p.name)]=(p/'stat').read_text().split(') ',1)[1].split()[19]
  except (FileNotFoundError,PermissionError,ProcessLookupError):pass
 return out
terminated=[]
for signum in (signal.SIGTERM,signal.SIGKILL):
 for pid,start in owned().items():
  try:
   p=Path('/proc')/str(pid)
   if (p/'stat').read_text().split(') ',1)[1].split()[19]==start:os.kill(pid,signum);terminated.append(pid)
  except (FileNotFoundError,ProcessLookupError):pass
 deadline=time.monotonic()+8
 while owned() and time.monotonic()<deadline:time.sleep(.25)
 if not owned():break
result=dict(paused=True,resume_authorized=False,auto_start_fenced=(audit/'started.json').exists(),owned_remaining=len(owned()),terminated_pids=sorted(set(terminated)),prior_npu_started=prior.get('npu_started',False),device_polling=False)
(audit/'user-paused.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
""".replace('NODE_CODE',repr(NODE_CODE))
def stop(suffix):
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),'python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=35)
 assert p.returncode==0,'Scoped stop failed on '+str(suffix)+': '+p.stderr[-500:]
 return dict(host=suffix,**json.loads(p.stdout))
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(stop,[61,62]))
print(json.dumps(dict(paused=True,resume_authorized=False,hosts=rows)))
'''.replace('repr(NODE_CODE)',repr(repr(node_code)))
compile(remote,'dispatch-full-stop','exec')
result=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=50))
assert all(row['owned_remaining']==0 and row['auto_start_fenced'] for row in result['hosts']),json.dumps(result)
Path('dispatch-full-paused.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
