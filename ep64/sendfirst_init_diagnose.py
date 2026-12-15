"""Read only this failed run's rank stages, scoped device logs and occupancy."""
import concurrent.futures,json,os,shlex,shutil,subprocess
from pathlib import Path
STATE=Path.cwd()/'sendfirst-notimer01'
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(native) if native.is_file() else shutil.which('ssh')
CODE=r'''
import collections,json,os,re,subprocess
from pathlib import Path
r=Path('/dev/shm/codex-megamoe-ep64-sendfirst-bs256-notimer01')
rows=[]
for p in (r/'torchrun-logs').rglob('stdout.log'):
 events=[]
 for line in p.read_text(errors='replace').splitlines():
  try:
   x=json.loads(line)
   if 'stage' in x:events.append(x)
  except ValueError:pass
 if events:rows.append(dict(rank=events[-1].get('rank'),stage=events[-1]['stage'],stages=[x['stage'] for x in events]))
logs=[]
paths=[p for p in (r/'device-logs').rglob('*') if p.is_file()]
paths.sort(key=lambda p:p.stat().st_mtime,reverse=True)
for p in paths[:24]:
 if p.stat().st_size>64*1024**2:continue
 with p.open('rb') as f:
  f.seek(max(0,p.stat().st_size-1024*1024));lines=f.read().decode(errors='replace').splitlines()
 found=[x[:1200] for x in lines if re.search(r'\[(ERROR|EVENT)\]|error|failed|timeout|MemReg|memreg|ubmem',x,re.I)]
 if found:logs.append(dict(path=str(p.relative_to(r)),bytes=p.stat().st_size,lines=found[-5:]))
 if len(logs)==5:break
proc=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=15)
print(json.dumps(dict(ranks=sorted(rows,key=lambda x:x['rank']),device_log_files=len(paths),logs=logs,device0_query_exit=proc.returncode,device0_no_process='No process in device.' in proc.stdout,root_free=shutil.disk_usage('/home').free if False else None)))
'''
def one(n):
 p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10',f'ep64-{n}','docker exec deepep_test python3 -c '+shlex.quote(CODE)],capture_output=True,text=True,timeout=65)
 (STATE/f'{n}-init-diagnose.stdout').write_text(p.stdout,encoding='utf-8');(STATE/f'{n}-init-diagnose.stderr').write_text(p.stderr,encoding='utf-8')
 assert p.returncode==0,'Read-only diagnosis failed '+str(n)
 return dict(alias=f'ep64-{n}',**json.loads(p.stdout.splitlines()[-1]))
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,range(57,65)))
report=dict(hosts=rows,read_only=True)
(STATE/'init-diagnose.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report))
