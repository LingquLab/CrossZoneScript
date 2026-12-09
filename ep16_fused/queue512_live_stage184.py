"""Read bounded live launch/compiler evidence; never launch a device test."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,subprocess,time
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/fixed-queue512-v1')
s=json.loads((root/'receipt.json').read_text());out={'read_only':True,'checked_at':time.time(),'status':s.get('status'),'stage':s.get('stage'),'cases':[]}
for row in s.get('cases',[]):
 name=f"{row['variant']}-bs{row['batch']}-m512-queue512-v1";d=root/name
 r={k:row.get(k) for k in ('status','pid','started','exit_code','elapsed_seconds','occupancy_samples','queue_diagnostic_count','queue_diagnostics','posttest_idle')}
 r['logs']={}
 for n in ('stdout.log','stderr.log'):
  p=d/n
  if not p.exists():continue
  with p.open('rb') as f:
   f.seek(max(0,p.stat().st_size-16000));lines=f.read().decode(errors='replace').splitlines()
  r['logs'][n]={'bytes':p.stat().st_size,'mtime':p.stat().st_mtime,'tail':[x[:350] for x in lines[-12:]]}
 rows={}
 for p in pathlib.Path('/proc').iterdir():
  if not p.name.isdigit():continue
  try:
   a=(p/'stat').read_text().split(') ',1)[1].split();rows[int(p.name)]={'pid':int(p.name),'ppid':int(a[1]),'state':a[0],'comm':(p/'comm').read_text().strip()}
  except (OSError,ValueError,IndexError):pass
 own={row.get('pid')}
 for _ in range(8):
  more={pid for pid,v in rows.items() if v['ppid'] in own};before=len(own);own.update(more)
  if len(own)==before:break
 r['processes']=[rows[p] for p in sorted(x for x in own if x in rows)][:40]
 r['recent_cache_files']=[{'name':str(p.relative_to(root/'candidate-jit-cache')),'bytes':p.stat().st_size,'mtime':p.stat().st_mtime} for p in sorted((root/'candidate-jit-cache').rglob('*'),key=lambda p:p.stat().st_mtime,reverse=True) if p.is_file()][:8]
 out['cases'].append(r)
print(json.dumps(out,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=60)
if p.returncode:raise RuntimeError(p.stderr[-500:])
assert len(p.stdout.encode())<24000
print(p.stdout.strip())
