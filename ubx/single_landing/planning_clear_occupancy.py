"""On explicit user authorization, terminate only current NPU occupiers on the selected test devices and verify idle."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import shlex
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
assert cfg.get('authorized') is True
inventory=json.loads(Path(__file__).with_name('planning_env_list.json').read_text())
assert inventory['version']==1 and inventory['defaults']['devices']==list(range(16))
assert [row['host'] for row in inventory['environments']]==['90.90.93.188','90.90.93.79']
remote=r'''import concurrent.futures,json,os,re,signal,subprocess,sys,time
from pathlib import Path
devices=json.loads(sys.argv[1])
def probe(device):
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=10)
  valid=p.returncode==0 and re.search(r'NPU ID\s*:\s*'+str(device)+r'\b',p.stdout)
  processes=[{'pid':int(pid),'name':name} for pid,name in re.findall(r'Process id\s*:\s*(\d+)\s+Process name:\s*(\S+)',p.stdout)]
  state='busy' if valid and processes else 'idle' if valid and 'No process in device.' in p.stdout else 'unknown'
  return {'device':device,'state':state,'processes':processes}
 except subprocess.TimeoutExpired:
  return {'device':device,'state':'unknown','processes':[]}
def snapshot():
 with concurrent.futures.ThreadPoolExecutor(max_workers=len(devices)) as pool:
  return list(pool.map(probe,devices))
def identity(pid):
 try:
  fields=(Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()
  if fields[0] in ('Z','X'): return None
  return (fields[19],os.readlink('/proc/'+str(pid)+'/exe'))
 except (OSError,IndexError): return None
def send(pid,expected,fd,sig):
 if identity(pid)!=expected: return False
 try:
  if fd is not None: signal.pidfd_send_signal(fd,sig,None,0)
  else: os.kill(pid,sig)
  return True
 except ProcessLookupError: return False
result={'before':snapshot(),'terminated':[],'forced':[],'passes':0}
current=result['before']
for attempt in range(2):
 if any(row['state']=='unknown' for row in current): break
 if all(row['state']=='idle' for row in current): break
 result['passes']+=1
 targets={process['pid']:process['name'] for row in current for process in row['processes']}
 selected=[]
 try:
  for pid,name in targets.items():
   expected=identity(pid)
   if expected is None: continue
   fd=None
   try:
    if hasattr(os,'pidfd_open') and hasattr(signal,'pidfd_send_signal'): fd=os.pidfd_open(pid,0)
   except ProcessLookupError: continue
   selected.append((pid,expected,fd))
   if send(pid,expected,fd,signal.SIGTERM): result['terminated'].append(pid)
  deadline=time.monotonic()+6
  while time.monotonic()<deadline and any(identity(pid)==expected for pid,expected,fd in selected):
   time.sleep(.2)
  for pid,expected,fd in selected:
   if identity(pid)==expected and send(pid,expected,fd,signal.SIGKILL): result['forced'].append(pid)
 finally:
  for pid,expected,fd in selected:
   if fd is not None: os.close(fd)
 time.sleep(1)
 current=snapshot()
result['after']=current
result['idle']=all(row['state']=='idle' for row in current)
print(json.dumps(result,separators=(',',':')))
raise SystemExit(0 if result['idle'] else 1)
'''

def clean(environment):
    host=environment['host']
    devices=environment.get('devices',inventory['defaults']['devices'])
    result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,
        'python3 - '+shlex.quote(json.dumps(devices))],input=remote.encode(),capture_output=True,timeout=70)
    evidence=json.loads(result.stdout) if result.stdout else {}
    Path('cleanup-'+host+'.json').write_text(json.dumps(dict(exit=result.returncode,evidence=evidence,
        stderr=result.stderr.decode(errors='replace')),indent=2),encoding='utf-8')
    return dict(host=host,exit=result.returncode,terminated=evidence.get('terminated',[]),
        forced=evidence.get('forced',[]),before_busy=[r['device'] for r in evidence.get('before',[]) if r['state']=='busy'],
        after=[r['state'] for r in evidence.get('after',[])],idle=evidence.get('idle',False))
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results=list(pool.map(clean,inventory['environments']))
print(json.dumps(dict(hosts=results),separators=(',',':')))
raise SystemExit(0 if all(r['exit']==0 and r['idle'] for r in results) else 1)
