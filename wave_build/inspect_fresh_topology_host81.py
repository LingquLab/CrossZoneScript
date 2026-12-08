"""Collect current SDK topology and bounded structural differences; no /etc writes."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import collections,ctypes,hashlib,json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-sparse-f2d2240-host81-bs128-v1')
sdk=Path('/root/deepep-build-validation/ep16-compact11-sdk-4e32ddc-host81-v1/project/third-party/shmem/install/shmem')
utils=ctypes.CDLL(str(sdk/'lib/libshmem_utils.so'),mode=ctypes.RTLD_GLOBAL)
lib=ctypes.CDLL(str(sdk/'lib/libshmem.so'),mode=ctypes.RTLD_GLOBAL)
api=lib.topo_addr_info_get_all;api.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_size_t)];api.restype=ctypes.c_int
buf=ctypes.create_string_buffer(1024*1024);size=ctypes.c_size_t(len(buf));ret=api(buf,ctypes.byref(size));assert ret==0
payload=buf.raw[:size.value].rstrip(b'\0');fresh=json.loads(payload)
saved=Path('/root/deepep-build-validation/ubx-ep16-urma-topology-validation-a4adfb1-host81-v1/topology-repair-1796652114145888159/hccl_rootinfo.candidate.json');old=json.loads(saved.read_bytes())
dest=root/'rootinfo-current-candidate.json';assert not dest.exists();dest.write_bytes(payload)
diff=[]
def compare(a,b,path=''):
 if type(a)!=type(b):diff.append(dict(path=path,kind='type'));return
 if isinstance(a,dict):
  for k in sorted(a.keys()|b.keys()):
   if k not in a or k not in b:diff.append(dict(path=path+'/'+k,kind='missing'))
   else:compare(a[k],b[k],path+'/'+k)
 elif isinstance(a,list):
  if len(a)!=len(b):diff.append(dict(path=path,kind='length',old=len(a),current=len(b)))
  for i,(x,y) in enumerate(zip(a,b)):compare(x,y,path+'/'+str(i))
 elif a!=b:
  row=dict(path=path,kind='value')
  if path in ['/version','/rank_count','/topo_file_path']:row.update(old=a,current=b)
  diff.append(row)
compare(old,fresh)
counts=collections.Counter();keys=collections.Counter()
def walk(value):
 if isinstance(value,dict):
  for k,v in value.items():
   keys[k]+=1
   if k in ['net_type','addr_type','address_type'] and isinstance(v,(str,int)):counts[k+':'+str(v)]+=1
   walk(v)
 elif isinstance(value,list):
  for v in value:walk(v)
walk(fresh)
driver=Path(fresh['topo_file_path'])
summary=dict(status='CURRENT_CANDIDATE_COLLECTED',device_launch=False,system_configuration_modified=False,candidate=str(dest),sha256=hashlib.sha256(payload).hexdigest(),rank_count=fresh.get('rank_count'),device_ids=[r.get('device_id') for r in fresh.get('rank_list',[])],driver_topology=str(driver),driver_exists=driver.is_file(),field_counts=dict(keys),address_type_counts=dict(counts),difference_count=len(diff),differences=diff[:24])
(root/'rootinfo-current-summary.json').write_text(json.dumps(summary,indent=2))
print(json.dumps(summary,separators=(',',':')))
'''
wrapper='import subprocess,sys\nq=subprocess.run(["bash","--noprofile","--norc","-c",'+repr('source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\npython3 -')+'],input='+repr(CODE)+',text=True,capture_output=True)\nsys.stdout.write(q.stdout);sys.stderr.write(q.stderr);sys.exit(q.returncode)\n'
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=wrapper,capture_output=True,text=True,timeout=120)
Path('fresh-topology-inspect.stdout.log').write_text(q.stdout);Path('fresh-topology-inspect.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Current topology collection incomplete; inspect saved evidence without replay'
print(q.stdout.strip())
