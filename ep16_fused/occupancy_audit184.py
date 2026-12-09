import subprocess
from transport import find_ssh
REMOTE=r'''
import hashlib,json,os,pathlib,re,subprocess
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1')
r={'read_only':True,'inventory':json.loads((root/'env_list.json').read_text()),'checker_sha256':hashlib.sha256((root/'check_npu_status.py').read_bytes()).hexdigest()}
q=subprocess.run(['python3',str(root/'check_npu_status.py'),str(root/'env_list.json'),'--wait-timeout','0'],text=True,capture_output=True,timeout=30)
r['checker']={'rc':q.returncode,'stdout':q.stdout[-5000:],'stderr':q.stderr[-500:]}
r['raw_devices']=[];ids=set()
for i in range(16):
 q=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],env={**os.environ,'LC_ALL':'C'},text=True,capture_output=True,timeout=15)
 pids=re.findall(r'Process id\s*:\s*(\d+)',q.stdout);ids.update(pids)
 r['raw_devices'].append({'id':i,'rc':q.returncode,'stdout':q.stdout[:700],'pids':pids})
r['processes']=[]
for pid in sorted(ids):
 q=subprocess.run(['ps','-p',pid,'-o','pid=,ppid=,stat=,etime=,comm='],text=True,capture_output=True,timeout=5)
 r['processes'].append(q.stdout.strip())
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=180)
if p.returncode:raise RuntimeError(p.stderr[-400:])
print(p.stdout.strip())
