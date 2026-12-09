"""Read NPU process occupancy and build prerequisites on the two authorized hosts."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
assert re.fullmatch(r'ep32-source-plan-[a-z0-9-]+',cfg['namespace'])
namespace=Path(cfg['namespace']);namespace.mkdir(exist_ok=True)
inventory=json.loads(Path(__file__).with_name('env_list.json').read_text())
assert inventory['version']==1 and inventory['defaults']['devices']==list(range(16))
remote=r'''
import concurrent.futures,json,re,shutil,subprocess
from pathlib import Path
def probe(device):
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=10)
  valid=p.returncode==0 and re.search(r'NPU ID\s*:\s*'+str(device)+r'\b',p.stdout)
  state='idle' if valid and 'No process in device.' in p.stdout else 'busy' if valid and 'Process id' in p.stdout else 'unknown'
  return dict(device=device,state=state,exit=p.returncode,output=p.stdout,error=p.stderr)
 except (subprocess.TimeoutExpired,OSError) as e:return dict(device=device,state='unknown',error=type(e).__name__)
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool: devices=list(pool.map(probe,range(16)))
roots=[Path('/usr/local/Ascend/ascend-toolkit/latest'),Path('/usr/local/Ascend/cann')]
roots += list(Path('/usr/local/Ascend').glob('cann-*'))
toolkits=[]
for root in roots:
 if not root.exists():continue
 versions=[]
 for p in [root/'version.cfg',root/'version.info',root/'ascend_toolkit_install.info',*root.glob('*-linux/ascend_toolkit_install.info')]:
  if p.is_file():versions.append(dict(file=str(p),text=p.read_text(errors='replace')[:3000]))
 toolkits.append(dict(root=str(root),resolved=str(root.resolve()),set_env=(root/'set_env.sh').is_file(),versions=versions))
p=subprocess.run(['ibv_devices'],capture_output=True,text=True,timeout=10)
nics=[line.split()[0] for line in p.stdout.splitlines() if re.match(r'\s*hrn\w+\s',line)]
qualification=Path('/root/ubx-hccl-qualification')
records=[str(p) for p in qualification.glob('*/record.json')][:12] if qualification.exists() else []
print(json.dumps(dict(devices=devices,toolkits=toolkits,nics=nics,nic_exit=p.returncode,
 free_gib=round(shutil.disk_usage('/root').free/2**30,1),qualification_records=records),separators=(',',':')))
'''
def check(row):
 host=row['host']
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','StrictHostKeyChecking=accept-new',
  'root@'+host,'python3 -'],input=remote.encode(),capture_output=True,timeout=35)
 evidence=dict(host=host,exit=p.returncode)
 if p.returncode==0:evidence.update(json.loads(p.stdout))
 else:evidence['error']=p.stderr.decode(errors='replace')[-500:]
 return evidence
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: evidence=list(pool.map(check,inventory['environments']))
(namespace/'preflight.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')
compact=[]
for e in evidence:
 toolkits=[];seen=set()
 for t in e.get('toolkits',[]):
  if t['resolved'] in seen:continue
  seen.add(t['resolved'])
  toolkits.append(dict(root=t['root'],resolved=t['resolved'],set_env=t['set_env'],
   versions=[dict(file=v['file'],text=v['text'][:250]) for v in t['versions'][:2]]))
 compact.append(dict(host=e['host'],exit=e['exit'],idle=[d['device'] for d in e.get('devices',[]) if d['state']=='idle'],
  busy=[dict(device=d['device'],processes=re.findall(r'Process id\s*:\s*(\d+)\s+Process name:\s*(\S+)',d.get('output',''))) for d in e.get('devices',[]) if d['state']=='busy'],
  unknown=[d['device'] for d in e.get('devices',[]) if d['state']=='unknown'],
  toolkits=toolkits[:4],nics=e.get('nics',[]),free_gib=e.get('free_gib'),
  qualification_records=e.get('qualification_records',[]),error=e.get('error')))
output=json.dumps(dict(namespace=str(namespace),hosts=compact),separators=(',',':'))
assert len(output.encode())<6500
print(output)
assert all(e['exit']==0 and len(e.get('devices',[]))==16 and all(d['state']!='unknown' for d in e['devices']) for e in evidence)
