"""Read requested alternative hosts without launching device work."""
import concurrent.futures,json,subprocess
from transport import find_ssh
REMOTE=r'''
import concurrent.futures,json,pathlib,re,subprocess
r={'read_only':True,'devices':[],'cann':[],'receipts':[]}
def device(i):
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=15)
 return {'id':i,'rc':p.returncode,'pids':re.findall(r'Process id\s*:\s*(\d+)',p.stdout)}
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:r['devices']=list(pool.map(device,range(16)))
p=subprocess.run(['rdma','link','show'],capture_output=True,text=True,timeout=10);r['rdma_links']={'rc':p.returncode,'lines':p.stdout.splitlines()[:12]}
for p in pathlib.Path('/usr/local/Ascend').glob('cann*'):r['cann'].append(str(p))
base=pathlib.Path('/root/deepep-build-validation')
if base.exists():
 for p in sorted(base.glob('ep16*/**/prepare-receipt.json'))[:100]:
  try:d=json.loads(p.read_text())
  except (OSError,ValueError):continue
  row={k:d.get(k) for k in ('status','revision','candidate_revision','python','candidate_python','baseline_python','cann','sdk','test_script') if d.get(k)}
  if row:r['receipts'].append({'path':str(p),'fields':row})
  if len(r['receipts'])>=12:break
r['gids']=[]
for dev in sorted(pathlib.Path('/sys/class/infiniband').glob('*')):
 g=dev/'ports/1/gids';r['gids'].append({'device':dev.name,'values':{p.name:p.read_text().strip() for p in g.glob('[013]')}})
print(json.dumps(r,separators=(',',':')))
'''
def check(host):
 try:
  p=subprocess.run([*find_ssh(host),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=120)
  return {'host':host,'rc':p.returncode,'result':json.loads(p.stdout) if p.returncode==0 else {'error':p.stderr[-500:]}}
 except Exception as e:return {'host':host,'error':str(e)[:300]}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:out=list(pool.map(check,['90.90.93.188','90.90.93.79']))
s=json.dumps({'hosts':out},separators=(',',':'));assert len(s.encode())<30000;print(s)
