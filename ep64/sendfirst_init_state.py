import concurrent.futures,json,os,shlex,shutil,subprocess
from pathlib import Path
STATE=Path.cwd()/'sendfirst-notimer01'
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(native) if native.is_file() else shutil.which('ssh')
CODE=r'''
import json
from pathlib import Path
r=Path('/dev/shm/codex-megamoe-ep64-sendfirst-bs256-notimer01')
processes=[]
for p in (r/'torchrun-logs').rglob('stdout.log'):
 for line in p.read_text(errors='replace').splitlines():
  try:x=json.loads(line)
  except ValueError:continue
  if x.get('stage')=='prepare_reference':
   proc=Path('/proc')/str(x['pid']);cmd=proc/'cmdline'
   own=cmd.exists() and str(r).encode() in cmd.read_bytes()
   processes.append(dict(rank=x['rank'],pid=x['pid'],own_process_alive=own,wchan=(proc/'wchan').read_text().strip() if own else None))
logs=[]
for p in sorted((r/'device-logs/run/plog').glob('*'))[:2]:
 lines=p.read_text(errors='replace').splitlines()
 logs.append(dict(path=str(p.relative_to(r)),tail=[x[:650] for x in lines[-8:]]))
print(json.dumps(dict(processes=processes,logs=logs,node_result=json.loads((r/'node-result.json').read_text()),run_started_mtime=(r/'started.json').stat().st_mtime,result_mtime=(r/'node-result.json').stat().st_mtime)))
'''
def one(n):
 p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10',f'ep64-{n}','docker exec deepep_test python3 -c '+shlex.quote(CODE)],capture_output=True,text=True,timeout=40)
 assert p.returncode==0
 return dict(alias=f'ep64-{n}',**json.loads(p.stdout.splitlines()[-1]))
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:hosts=list(pool.map(one,(57,58,64)))
occupancy=sorted(STATE.glob('occupancy-*.json'),key=lambda p:int(p.stem.split('-')[-1]))
report=dict(hosts=hosts,occupancy_checks=len(occupancy),wait_seconds=occupancy[-1].stat().st_mtime-occupancy[0].stat().st_mtime if occupancy else None,launch=json.loads((STATE/'launch.json').read_text()).get('revision'))
(STATE/'init-state.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
