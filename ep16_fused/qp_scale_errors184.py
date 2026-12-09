import json,subprocess
from transport import find_ssh
CODE=r'''
import json,pathlib,re,subprocess
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1');d=root/'qp-scale-diagnostic-v1'
start=(d/'probe.cpp').stat().st_mtime;groups={};out=[]
for p in sorted(pathlib.Path('/root/shmem/log').glob('*.log'),key=lambda p:p.stat().st_mtime):
 if p.stat().st_mtime<start:continue
 lines=[x[:700] for x in p.read_text(errors='replace').splitlines() if re.search(r'error|failed|invalid|timeout',x,re.I)]
 if not lines:continue
 signature=re.sub(r'rank\[\d+\]|pid\[\d+\]|channel\[\d+\]','N',lines[0].split('] ',1)[-1])
 if groups.get(signature,0)>=2:continue
 groups[signature]=groups.get(signature,0)+1;out.append({'file':str(p),'errors':lines[:5]})
 if len(out)>=10:break
q=subprocess.run(['python3',str(root/'check_npu_status.py'),str(root/'env_list.json')],capture_output=True,text=True,timeout=30)
print(json.dumps({'diagnostic_errors':out,'post_occupancy':json.loads(q.stdout) if q.stdout else {'exit_code':q.returncode}},separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=CODE,text=True,capture_output=True,timeout=90)
assert p.returncode==0,p.stderr[-1000:]
print(p.stdout.strip())
