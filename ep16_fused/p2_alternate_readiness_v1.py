"""Read-only inventory for the three user-requested hosts; no device launch."""
import concurrent.futures,json,subprocess
from transport import find_ssh

REMOTE=r'''
import concurrent.futures,json,pathlib,re,subprocess,time
base=pathlib.Path('/root/deepep-build-validation')
r={'read_only':True,'device_launch':False,'samples':[],'receipts':[]}
def query(i):
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=15)
 pids=[int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)]
 status='busy' if p.returncode==0 and pids else ('idle' if p.returncode==0 and 'No process in device' in p.stdout else 'indeterminate')
 return {'device':i,'status':status,'pids':pids,'rc':p.returncode}
for sample in range(2):
 with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:devices=list(pool.map(query,range(16)))
 r['samples'].append({'time':time.time(),'devices':devices})
 if sample==0:time.sleep(5)
r['idle']=all(d['status']=='idle' for s in r['samples'] for d in s['devices'])
r['cann']=[str(p) for p in pathlib.Path('/usr/local/Ascend').glob('cann*')]
paths=[]
for pattern in ['ep16-fused-rdma-*/prepare-receipt.json','ep16-fused-rdma-*/ll-st-bs32-m256-clock-v1/prepare-receipt.json','ep16-five-bench-*/prepare-receipt.json']:
 paths.extend(base.glob(pattern))
for p in sorted(paths)[:10]:
 try:d=json.loads(p.read_text())
 except (ValueError,OSError):continue
 fields={k:d[k] for k in ['status','revision','python','cann','sdk','test_script','runtimes'] if k in d}
 r['receipts'].append({'path':str(p),'fields':fields})
p=subprocess.run(['rdma','link','show'],capture_output=True,text=True,timeout=15)
r['rdma']={'rc':p.returncode,'links':p.stdout.splitlines()[:8]}
r['gids']=[{'device':p.name,'gid1':(p/'ports/1/gids/1').read_text().strip()} for p in sorted(pathlib.Path('/sys/class/infiniband').glob('*')) if (p/'ports/1/gids/1').is_file()]
print(json.dumps(r,separators=(',',':')))
'''
def check(host):
 try:
  p=subprocess.run([*find_ssh(host),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=100)
  return {'host':host,'rc':p.returncode,'result':json.loads(p.stdout) if p.returncode==0 else {'error':p.stderr[-400:]}}
 except Exception as e:return {'host':host,'error':str(e)[:200]}
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:results=list(pool.map(check,['90.90.93.84','90.90.93.79','90.90.93.188']))
output=json.dumps(results,separators=(',',':'))
assert len(output.encode())<30000
print(output)
