"""Read-only readiness check for EP16 native RDMA on host84."""
import json
import subprocess

from transport import find_ssh


REMOTE = r'''
import json,pathlib,re,subprocess
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host84-v1')
r={'host':'90.90.93.84','read_only':True,'device_launch':False}
for label,path in [('build',root/'build-receipt.json'),('prepare',root/'ll-st-bs32-m256-clock-v1/prepare-receipt.json'),('test',root/'ll-st-bs32-m256-clock-v1/test-receipt.json'),('retry',root/'ll-st-bs32-m256-clock-v1/test-receipt-attempt2.json')]:
 if path.is_file():
  d=json.loads(path.read_text());r[label]={k:d.get(k) for k in ['status','revision','phase','error','first_errors','python','cann','sdk','exit_code','device_launch']}
r['devices']=[]
for i in range(16):
 q=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=12)
 r['devices'].append({'id':i,'rc':q.returncode,'pids':re.findall(r'Process id\s*:\s*(\d+)',q.stdout)})
q=subprocess.run(['rdma','link','show'],capture_output=True,text=True,timeout=12)
r['rdma_links']={'rc':q.returncode,'lines':q.stdout.splitlines()[:10]}
q=subprocess.run(['ip','-j','addr','show'],capture_output=True,text=True,timeout=12)
if q.returncode==0:
 r['interfaces']=[{'name':d['ifname'],'state':d.get('operstate'),'ipv4':[a['local'] for a in d.get('addr_info',[]) if a['family']=='inet']} for d in json.loads(q.stdout) if d['ifname'].startswith(('ens10','enP1s10'))]
print(json.dumps(r,separators=(',',':')))
'''


p = subprocess.run([*find_ssh('90.90.93.84'), 'python3 -'], input=REMOTE,
                   text=True, capture_output=True, timeout=220)
if p.returncode:
    raise RuntimeError('host84 readiness failed: ' + p.stderr[-400:])
print(p.stdout.strip())
