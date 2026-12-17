import json
from pathlib import Path
from auth import run_jump

remote=r'''import concurrent.futures,json,shlex,subprocess
from datetime import datetime,timezone
code="""import concurrent.futures,json,re,subprocess
def one(i):
 p=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=8)
 ids=[int(x) for x in re.findall(r'Process id:\\s*(\\d+)',p.stdout)]
 state='busy' if ids else ('idle' if p.returncode==0 and 'No process in device.' in p.stdout else 'unknown')
 return dict(device=i,state=state,pids=ids)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(one,range(8)))
p=subprocess.run(['docker','exec','megamoe_hzy_p257','test','-f','/dev/shm/dispatch-full-babd8e0-9deb6eb9/compiled.json'],capture_output=True,timeout=8)
print(json.dumps(dict(devices=devices,prepared=p.returncode==0)))
"""
def one(n):
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(n),'python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=22)
 if p.returncode:return dict(host=n,status='UNKNOWN',exit=p.returncode)
 return dict(host=n,**json.loads(p.stdout))
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,[59,61,62,63]))
print(json.dumps(dict(read_only=True,npu_started=False,time=datetime.now(timezone.utc).isoformat(),hosts=rows)))
'''
compile(remote,'dispatch-full-resources','exec')
result=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=45))
Path('dispatch-full-resource-status.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
