"""Read server184 RDMA resource owners and device handle holders without mutations."""
import json,os,shutil,subprocess
from pathlib import Path
REMOTE=r'''
import json,os,socket,subprocess,time
from pathlib import Path
from collections import Counter
assert socket.gethostname()=='root-184'
result={'host':'root@90.90.93.184','read_only':True,'timestamp_epoch_ms':round(time.time()*1000),'ports':[],'resources':[],'holders':[],'errors':[]}
nics=sorted(Path('/sys/class/infiniband').glob('*'))
for nic in nics:
 for port in sorted((nic/'ports').glob('*')):
  result['ports'].append({'nic':nic.name,'port':port.name,'state':(port/'state').read_text().strip(),'rate':(port/'rate').read_text().strip()})
for kind in ('qp','cq','mr','ctx','pd'):
 try:
  r=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=10)
  if r.returncode:raise RuntimeError('rdma exit '+str(r.returncode))
  data=json.loads(r.stdout);owners=Counter();pids=set();entries=0
  def walk(value):
   global entries
   if isinstance(value,list):
    for v in value:walk(v)
   elif isinstance(value,dict):
    if 'pid' in value or 'comm' in value or any(k in value for k in ('lqpn','cqn','mrn','ctxn','pdn')):
     entries+=1
     owners[str(value.get('comm','unknown'))]+=1
     if int(value.get('pid',0))>0:pids.add(int(value['pid']))
    for v in value.values():
     if isinstance(v,(dict,list)):walk(v)
  walk(data)
  result['resources'].append({'kind':kind,'entries':entries,'owners':dict(owners),'pids':sorted(pids)})
 except Exception as e:result['errors'].append(kind+': '+str(e))
deadline=time.monotonic()+15
for p in Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 if time.monotonic()>deadline:
  result['errors'].append('handle scan timed out');break
 try:
  found=set()
  for fd in (p/'fd').iterdir():
   try:target=os.readlink(fd)
   except FileNotFoundError:continue
   if target.startswith('/dev/infiniband/'):found.add(Path(target).name)
  if found:result['holders'].append({'pid':int(p.name),'name':(p/'comm').read_text().strip(),'devices':sorted(found)})
 except FileNotFoundError:pass
 except PermissionError:result['errors'].append('permission denied scanning pid '+p.name)
text=json.dumps(result,separators=(',',':'));assert len(text.encode())<24000
print(text)
'''
ssh=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
ssh=str(ssh) if ssh.exists() else shutil.which('ssh')
r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','root@90.90.93.184','python3 -'],input=REMOTE.encode(),capture_output=True,timeout=100)
Path('nic184-occupancy.stdout').write_bytes(r.stdout)
Path('nic184-occupancy.stderr').write_bytes(r.stderr)
assert r.returncode==0,'read-only probe failed; see saved logs'
d=json.loads(r.stdout)
print(json.dumps(d,separators=(',',':')))
