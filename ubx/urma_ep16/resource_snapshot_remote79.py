"""Read current NPU and RDMA resources without signaling or changing configuration."""
import json,os,re,subprocess,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
NICS={'hrn5_'+str(i) for i in range(8)}
def query(argv):
 try:
  r=subprocess.run(argv,capture_output=True,text=True,timeout=12)
  return r.returncode,r.stdout,r.stderr[-200:]
 except Exception as e:return -1,'',str(e)[:200]
def npu(i):
 rc,out,err=query(['npu-smi','info','-t','proc-mem','-i',str(i)])
 valid=rc==0 and bool(re.search(rf'NPU ID\s*:\s*{i}\b',out)) and bool('No process in device' in out or 'Process id' in out)
 return {'device':i,'valid':valid,'pids':sorted(set(map(int,re.findall(r'Process id\s*:\s*(\d+)',out,re.I)))),'error':err if not valid else ''}
def resource(kind):
 rc,out,err=query(['rdma','-j','resource','show',kind]);row={'kind':kind,'exit':rc,'entries':0,'pid_entries':0,'pids':[],'per_nic':{},'error':err}
 if rc:return row
 try:data=json.loads(out)
 except Exception as e:row['error']=str(e)[:100];return row
 pids=set()
 def walk(v,dev=None):
  if isinstance(v,list):
   for x in v:walk(x,dev)
  elif isinstance(v,dict):
   dev=str(v.get('ifname',v.get('dev',dev))).split('/')[0]
   # rdma JSON leaf objects carry the resource identity; parent containers do not count.
   fields={'qp':'lqpn','cq':'cqn','mr':'mrn','ctx':'ctxn','pd':'pdn'}
   if dev in NICS and (fields[kind] in v or 'pid' in v or 'kern_name' in v):
    row['entries']+=1;row['per_nic'][dev]=row['per_nic'].get(dev,0)+1
    if 'pid' in v:row['pid_entries']+=1;pids.add(int(v['pid']))
   for x in v.values():
    if isinstance(x,(dict,list)):walk(x,dev)
 walk(data);row['pids']=sorted(pids);row['json_records']=len(data) if isinstance(data,list) else None
 return row
with ThreadPoolExecutor(max_workers=8) as pool:cards=list(pool.map(npu,range(16)))
with ThreadPoolExecutor(max_workers=5) as pool:resources=list(pool.map(resource,['qp','cq','mr','ctx','pd']))
verbs={}
for p in Path('/sys/class/infiniband_verbs').glob('uverbs*'):
 try:
  n=(p/'ibdev').read_text().strip() if (p/'ibdev').is_file() else next((q.name for q in (p/'device/infiniband').iterdir() if q.name in NICS),'')
  if n in NICS:verbs[p.name]=n
 except OSError:pass
holders=[];tests=[];errors=[];deadline=time.monotonic()+15
resource_pids={p for r in resources for p in r['pids']}|{p for r in cards for p in r['pids']}
for p in Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 if time.monotonic()>deadline:errors.append('process scan deadline');break
 try:
  name=(p/'comm').read_text().strip();exe=Path(os.readlink(p/'exe')).name
  fds=[]
  for fd in (p/'fd').iterdir():
   try:
    target=os.readlink(fd)
    if target.startswith('/dev/infiniband/'):fds.append(Path(target).name)
   except FileNotFoundError:pass
  row={'pid':int(p.name),'name':name,'executable':exe,'verbs':sorted(set(fds))}
  if fds or int(p.name) in resource_pids:holders.append(row)
  if exe.startswith(('ubx_','dispatch_')):tests.append(row)
 except FileNotFoundError:pass
 except PermissionError:errors.append('permission denied pid '+p.name)
result={'read_only':True,'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'npu':cards,'rdma':resources,'uverbs_mapping':verbs,'holders':holders[:24],'holder_count':len(holders),'test_processes':tests[:24],'scan_errors':errors[:10],'limitation':'point-in-time userspace and driver-exported resources; zero visible counts do not prove absence of internal driver state'}
s=json.dumps(result);assert len(s.encode())<14000;print(s)
