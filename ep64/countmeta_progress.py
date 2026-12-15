"""Read live task processes and count-metadata stage receipts without launching work."""
import concurrent.futures,json,os,shlex,shutil,subprocess
from pathlib import Path
root=Path.cwd();state=root/'countmeta-correctness01';bootstrap=root/'countmeta-correctness-shallow01'
ps="Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^python' -and $_.CommandLine -like '*countmeta_correctness_run64.py*' } | Select-Object ProcessId,ParentProcessId | ConvertTo-Json -Compress"
p=subprocess.run(['powershell.exe','-NoProfile','-Command',ps],capture_output=True,text=True,timeout=45)
assert p.returncode==0,'Live task process query failed'
live=json.loads(p.stdout) if p.stdout.strip() else [];live=live if isinstance(live,list) else [live]
report=dict(launched=(state/'launch.json').exists(),finished=(state/'result.json').exists(),live_correctness_launchers=live,occupancy_checks=len(list(state.glob('occupancy-*.json'))))
if (bootstrap/'execution-result.json').exists():report['execution_result']=json.loads((bootstrap/'execution-result.json').read_text())
paths=sorted(state.glob('occupancy-*.json'),key=lambda p:p.stat().st_mtime)
if paths:report['last_occupancy']=[dict(alias=x['alias'],all_idle=x['all_idle']) for x in json.loads(paths[-1].read_text())]
if report['finished']:
 result=json.loads((state/'result.json').read_text());report['result_status']=result['status'];report['revision']=result['revision'];report['exits']=result['exits']
 report['correctness_pass']=sum(z['correctness']=='PASS' for h in result['hosts'] for z in h['ranks']);report['trace_pass']=sum(z['trace_validation']=='PASS' for h in result['hosts'] for z in h['ranks'])
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(native) if native.is_file() else shutil.which('ssh')
RUN='/dev/shm/codex-megamoe-ep64-countmeta-bs256-correctness01'
REMOTE=r'''
import json,os
from pathlib import Path
r=Path(RUN);stages=[];errors=[]
for p in sorted((r/'torchrun-logs').rglob('stdout.log')):
 rows=[]
 for line in p.read_text(errors='replace').splitlines():
  if line.startswith('{'):
   try:rows.append(json.loads(line))
   except ValueError:pass
 if rows:
  row=rows[-1];pid=row.get('pid');alive=False
  if pid:
   try:os.kill(pid,0);alive=True
   except ProcessLookupError:pass
  stages.append(dict(row,own_worker_alive=alive))
for p in (r/'torchrun-logs').rglob('stderr.log'):
 for line in p.read_text(errors='replace').splitlines():
  if any(x in line for x in ('error:', 'AssertionError','RuntimeError','TimeoutError')) and len(errors)<4:errors.append(line[:700])
print(json.dumps(dict(started=(r/'started.json').exists(),stages=stages,errors=errors,node_result=json.loads((r/'node-result.json').read_text()) if (r/'node-result.json').exists() else None)))
'''
def read(n):
 p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','ep64-'+str(n),'docker exec deepep_test python3 -c '+shlex.quote('RUN='+repr(RUN)+'\n'+REMOTE)],capture_output=True,timeout=70)
 assert p.returncode==0,'Read-only remote stage query failed'
 return dict(alias='ep64-'+str(n),**json.loads([x for x in p.stdout.decode().splitlines() if x.startswith('{')][-1]))
if report['launched']:
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:report['hosts']=list(pool.map(read,range(57,65)))
(root/'countmeta-live-progress.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
