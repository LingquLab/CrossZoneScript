import json,subprocess
from transport import find_ssh
CODE=r'''
import json,pathlib,subprocess
r=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1');out={}
p=r/'pretest-occupancy-attempt5.json'
out['saved_occupancy']=json.loads(p.read_text()) if p.exists() else {'exists':False}
for name,args in [('current_occupancy',['python3',str(r/'check_npu_status.py'),str(r/'env_list.json')]),('npu_summary',['npu-smi','info'])]:
 try:
  q=subprocess.run(args,capture_output=True,text=True,timeout=45)
  out[name]={'rc':q.returncode,'stdout':q.stdout[-14000:],'stderr':q.stderr[-1200:]}
 except subprocess.TimeoutExpired:out[name]={'timeout':True}
print(json.dumps(out,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=CODE,text=True,capture_output=True,timeout=110)
assert p.returncode==0,p.stderr[-1200:]
print(p.stdout.strip())
