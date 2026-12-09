"""Read profiler failure evidence and identify current NPU occupants."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,re,subprocess
base=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/fixed-compare-v2/baseline-bs128-m512-fixed-v2')
r={'read_only':True,'phases':{},'log_errors':{}}
for p in base.glob('output/*/case_00000/normal/progress_rank_*.jsonl'):
 entries=[]
 for line in p.read_text(errors='replace').splitlines():
  try:entries.append(json.loads(line))
  except ValueError:pass
 r['phases'][p.stem]=[x.get('phase') for x in entries]
for name in ['stdout.log','stderr.log']:
 p=base/name
 if p.exists():
  lines=p.read_text(errors='replace').splitlines()
  r['log_errors'][name]=[x[:450] for x in lines if re.search(r'\[ERROR\]|No space|Permission denied|profiler.*fail|error.*profil|ValueError:',x,re.I)][:12]
rank=base/'output/baseline-bs128-m512-fixed-v2/case_00000/normal/clock_graph/dispatch/rank_005/replay_00'
r['profiler_files']=[];r['profiler_errors']=[]
if rank.exists():
 for p in rank.rglob('*'):
  if not p.is_file():continue
  if len(r['profiler_files'])<35:r['profiler_files'].append({'file':str(p.relative_to(rank)),'bytes':p.stat().st_size})
  if p.suffix in ['.log','.txt'] and p.stat().st_size<3000000:
   lines=p.read_text(errors='replace').splitlines()
   errors=[x[:400] for x in lines if re.search(r'ERROR|failed|No space|Permission denied',x)]
   if errors and len(r['profiler_errors'])<6:r['profiler_errors'].append({'file':str(p.relative_to(rank)),'errors':errors[:5]})
r['devices']=[];pids=set()
for i in range(16):
 q=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],text=True,capture_output=True,timeout=15)
 ids=sorted(set(re.findall(r'Process id\s*:\s*(\d+)',q.stdout)));pids.update(ids)
 r['devices'].append({'id':i,'rc':q.returncode,'pids':ids})
r['processes']=[]
for pid in sorted(pids):
 q=subprocess.run(['ps','-p',pid,'-o','pid=,ppid=,stat=,etime=,comm='],text=True,capture_output=True,timeout=5)
 r['processes'].append(q.stdout.strip())
q=subprocess.run(['df','-h',str(base)],capture_output=True,text=True,timeout=5);r['disk']=q.stdout.strip()
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=180)
if p.returncode:raise RuntimeError(p.stderr[-400:])
print(p.stdout.strip())
