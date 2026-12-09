"""Map current uncontended BS512 failure PCs to the exact cached kernel."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import collections,hashlib,json,pathlib,re,subprocess
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
case=root/'fixed-exact512-v2/candidate-bs512-m512-exact512-v2'
pids=set()
for p in case.glob('output/*/case_00000/normal/progress_rank_*.jsonl'):
 for line in p.read_text(errors='replace').splitlines():
  try:row=json.loads(line)
  except ValueError:continue
  pids.update(int(x) for x in re.findall(r'PID:(\d+)',row.get('error','')))
r={'read_only':True,'pids':sorted(pids),'faults':[],'objects':[]};offsets=collections.Counter()
for pid in sorted(pids)[:3]:
 for p in list(pathlib.Path('/root/ascend/log/debug/plog').glob(f'plog-{pid}_*.log'))[-1:]:
  with p.open('rb') as f:
   f.seek(max(0,p.stat().st_size-2000000));lines=f.read().decode(errors='replace').splitlines()
  faults=[]
  for line in lines:
   m=re.search(r'core id is (\d+).*?pc start: (0x[0-9a-f]+), current: (0x[0-9a-f]+)',line)
   if m:
    offset=int(m[3],16)-int(m[2],16);offsets[offset]+=1
    if len(faults)<8:faults.append({'core':int(m[1]),'pc_offset':hex(offset),'trap': 'trap' in line,'detail':line.split('extend info:')[-1][:180] if 'extend info:' in line else ''})
  r['faults'].append({'pid':pid,'file':p.name,'examples':faults,'kernel':[x[:400] for x in lines if 'fault kernel_name=' in x][:1]})
r['offset_counts']=[{'offset':hex(k),'count':v} for k,v in offsets.most_common(8)]
cache=root/'fixed-compare-v4/candidate-jit-cache'
for p in list(cache.rglob('kernel.o')):
 if not p.parent.name.startswith('dispatch.'):continue
 obj={'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size,'disassembly':[]}
 for offset,count in offsets.most_common(4):
  q=subprocess.run(['/usr/local/Ascend/cann-9.3.0/bin/llvm-objdump','-d',f'--start-address={max(0,offset-48)}',f'--stop-address={offset+32}',str(p)],capture_output=True,text=True,timeout=20)
  obj['disassembly'].append({'offset':hex(offset),'rc':q.returncode,'text':q.stdout[-2600:]})
 r['objects'].append(obj)
 if len(r['objects'])==2:break
out=json.dumps(r,separators=(',',':'));assert len(out.encode())<30000;print(out)
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=180)
if p.returncode:raise RuntimeError(p.stderr[-500:])
print(p.stdout.strip())
