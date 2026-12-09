"""Read saved/current NPU occupancy and identify executable ownership without signaling any process."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import shlex
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
candidate=cfg['candidate'];assert re.fullmatch('[0-9a-f]{40}',candidate)
namespace=Path('ep32-planning-'+candidate[:7])
state=json.loads((namespace/'prepare-state.json').read_text())
inventory=json.loads(Path(__file__).with_name('planning_env_list.json').read_text())
assert inventory['version']==1 and inventory['defaults']['devices']==list(range(16))
remote=r'''import concurrent.futures,json,os,re,subprocess,sys
roots=json.loads(sys.argv[1])
def probe(device):
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=10)
  valid=p.returncode==0 and re.search(r'NPU ID\s*:\s*'+str(device)+r'\b',p.stdout)
  matches=re.findall(r'Process id\s*:\s*(\d+)\s+Process name:\s*(\S+)\s+Process memory\(MB\):\s*(\d+)',p.stdout)
  rows=[]
  for pid,name,memory in matches:
   try: exe=os.readlink('/proc/'+pid+'/exe')
   except OSError: exe='unavailable'
   rows.append({'pid':int(pid),'name':name,'memory_mb':int(memory),'ours':any(exe.startswith(root+'/') for root in roots),'exe':exe})
  status='busy' if valid and 'Process id' in p.stdout else 'idle' if valid and 'No process in device.' in p.stdout else 'unknown'
  return {'device':device,'state':status,'processes':rows,'exit':p.returncode}
 except subprocess.TimeoutExpired:
  return {'device':device,'state':'unknown','processes':[],'error':'timeout'}
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
 rows=list(pool.map(probe,range(16)))
print(json.dumps(rows,separators=(',',':')))
'''
def check(environment):
 host=environment['host']
 roots=[build['hosts'][host]['root'] for build in state['builds']]
 args=shlex.quote(json.dumps(roots))
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 - '+args],
                 input=remote.encode(),capture_output=True,timeout=25)
 rows=json.loads(p.stdout) if p.returncode==0 else []
 (namespace/('occupancy-'+host+'.json')).write_text(json.dumps(dict(host=host,devices=rows)),encoding='utf-8')
 result=dict(host=host,exit=p.returncode,idle=[d['device'] for d in rows if d['state']=='idle'],
             unknown=[d['device'] for d in rows if d['state']=='unknown'],busy=[])
 for d in rows:
  if d['state']!='busy': continue
  processes=[{k:r[k] for k in ('pid','name','memory_mb','ours')} for r in d['processes']]
  result['busy'].append(dict(device=d['device'],processes=processes))
 if not rows: result['unknown']=list(range(16))
 return result
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 report=dict(hosts=list(pool.map(check,inventory['environments'])))
receipt=namespace/'cases/1107ece-bs32-full-attempt2/single-bs32-attempt2-execution.json'
if receipt.is_file():
 saved=json.loads(receipt.read_text())
 report['saved_blocked']=[dict(host=h['host'],exit=h['exit'],states=[d['state'] for d in h.get('devices',[])])
                         for h in saved.get('occupancy',[])]
output=json.dumps(report,separators=(',',':'))
assert len(output.encode())<6000
print(output)
