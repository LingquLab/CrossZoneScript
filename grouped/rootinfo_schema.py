# Copyright (c) 2026 TileXR Project.
# 只检查系统RootInfo的结构、类型和地址格式，不修改系统或产品。
from remote_preflight import ns,root
import json,shlex,concurrent.futures
code=r'''from pathlib import Path
import json,re,hashlib
p=Path('/etc/hccl_rootinfo.json');raw=p.read_bytes();j=json.loads(raw)
devices=[];topo=[]
def walk(x,path=''):
 if isinstance(x,dict):
  if 'topo_file_path' in x:topo.append(x['topo_file_path'])
  if 'device_id' in x:devices.append((path,x))
  for k,v in x.items():walk(v,path+'/'+str(k))
 elif isinstance(x,list):
  for i,v in enumerate(x):walk(v,path+'/'+str(i))
walk(j)
rows=[]
for path,d in devices[:2]:
 addresses=[]
 def add(x,path=''):
  if isinstance(x,dict):
   if 'addr' in x:
    a=x['addr'];ports=x.get('ports')
    addresses.append({'path':path,'keys':list(x),'addr_type':type(a).__name__,'addr_length':len(a) if isinstance(a,str) else None,'hex32':bool(isinstance(a,str) and re.fullmatch('[0-9a-fA-F]{32}',a)),'ports_type':type(ports).__name__,'ports_item_types':[type(v).__name__ for v in ports] if isinstance(ports,list) else [],'ports':ports[:8] if isinstance(ports,list) else ports})
   for k,v in x.items():add(v,path+'/'+str(k))
  elif isinstance(x,list):
   for i,v in enumerate(x):add(v,path+'/'+str(i))
 add(d)
 rows.append({'path':path,'keys':list(d),'device_id':d['device_id'],'local_id':d.get('local_id'),'addresses':addresses[:12]})
print(json.dumps({'sha256':hashlib.sha256(raw).hexdigest(),'root_keys':list(j) if isinstance(j,dict) else None,'device_count':len(devices),'topo_paths':topo,'device_examples':rows}))
'''
def query(i):
 p=ns['cloud'](i,'python3 -c '+shlex.quote(code),capture_output=True,timeout=45)
 d=root/'rootinfo-evidence';d.mkdir(exist_ok=True);(d/('node%d.out'%i)).write_bytes(p.stdout);(d/('node%d.err'%i)).write_bytes(p.stderr)
 assert p.returncode==0
 return {'node':i,'schema':json.loads(p.stdout.decode(errors='replace').splitlines()[-1])}
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as p:print(json.dumps(list(p.map(query,range(4)))))
