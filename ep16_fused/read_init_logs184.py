import json,subprocess
from transport import find_ssh
CODE=r'''
import json,pathlib,re,time,subprocess
out={'host':'90.90.93.184','read_only':True,'runtime_errors':[],'prior_launch_settings':[]}
roots=[pathlib.Path('/root/ascend/log'),pathlib.Path('/var/log/npu')]
candidates=[]
for root in roots:
 if root.exists():
  for p in root.rglob('*.log'):
   try:
    if p.is_file() and time.time()-p.stat().st_mtime<7200:candidates.append(p)
   except OSError:pass
for p in sorted(candidates,key=lambda p:p.stat().st_mtime,reverse=True)[:24]:
 try:
  with p.open('rb') as f:f.seek(max(0,p.stat().st_size-160000));lines=f.read().decode(errors='replace').splitlines()
  selected=[x[:650] for x in lines if re.search(r'\bERROR\b|\bERR\b|set.?device.*fail|init.*timeout|device.*timeout',x,re.I)]
  if selected:out['runtime_errors'].append({'file':str(p),'lines':selected[-6:]})
 except OSError:pass
 if len(out['runtime_errors'])>=8:break
base=pathlib.Path('/root/deepep-build-validation/ep16-p2p3-native212-host184-bs256-v1')
for p in list(base.rglob('*.sh'))[:100]:
 if any(x in p.parts for x in ['site-packages','third-party','.git']):continue
 lines=[x[:350] for x in p.read_text(errors='replace').splitlines() if re.search(r'export |source |torchrun|test_combine|ASCEND|HCCL|LD_LIBRARY',x)]
 if lines:out['prior_launch_settings'].append({'file':str(p),'lines':lines[:18]})
 if len(out['prior_launch_settings'])>=6:break
p=subprocess.run(['npu-smi','info','-t','board','-i','0'],capture_output=True,text=True,timeout=15)
out['board0']={'rc':p.returncode,'output':(p.stdout+p.stderr)[-2200:]}
print(json.dumps(out,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=CODE,text=True,capture_output=True,timeout=120)
assert p.returncode==0,p.stderr[-1200:]
print(p.stdout.strip())
