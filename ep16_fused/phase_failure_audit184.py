"""Read first failure and phase record coverage from failed private instrumentation."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import collections,json,pathlib,re
base=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/candidate-phase-be972cc-v1');case=base/'candidate-bs512-m512-be972cc-phase-v1';r={'read_only':True,'logs':{},'plogs':[]};pids=set();coverage={'sender':set(),'role':set()}
for f in case.glob('output/*/case_00000/normal/progress_rank_*.jsonl'):
 for line in f.read_text(errors='replace').splitlines():
  try:d=json.loads(line)
  except ValueError:continue
  pids.update(map(int,re.findall(r'PID:(\d+)',d.get('error',''))))
for n in ('stdout.log','stderr.log'):
 p=case/n;text=p.read_text(errors='replace');lines=text.splitlines();examples=[]
 for line in lines:
  for marker,kind in [('EP16_PS','sender'),('EP16_PR','role')]:
   m=re.search(marker+r' rank=(\d+) core=(\d+)',line)
   if m:coverage[kind].add(tuple(map(int,m.groups())))
  if ('EP16_P' in line or 'Error' in line or 'error' in line) and len(examples)<8:examples.append(line[:600])
 r['logs'][n]={'bytes':p.stat().st_size,'examples':examples}
r['phase_coverage']={k:len(v) for k,v in coverage.items()}
for pid in sorted(pids)[:2]:
 for p in list(pathlib.Path('/root/ascend/log/debug/plog').glob(f'plog-{pid}_*.log'))[-1:]:
  with p.open('rb') as f:f.seek(max(0,p.stat().st_size-2000000));lines=f.read().decode(errors='replace').splitlines()
  offsets=collections.Counter()
  for line in lines:
   m=re.search(r'pc start: (0x[0-9a-f]+), current: (0x[0-9a-f]+)',line)
   if m:offsets[hex(int(m[2],16)-int(m[1],16))]+=1
  r['plogs'].append({'pid':pid,'first_errors':[x[:700] for x in lines if '[ERROR]' in x][:3],'kernel':[x[:600] for x in lines if 'fault kernel_name=' in x][:1],'offsets':offsets.most_common(6)})
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=90)
if p.returncode:raise RuntimeError(p.stderr[-500:])
print(p.stdout.strip())
