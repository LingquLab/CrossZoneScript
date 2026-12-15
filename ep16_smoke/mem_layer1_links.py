"""Inspect layer 1 topology endpoint groups for the measured peer slots."""
import base64,json
from pathlib import Path
from auth import run_jump

node=r"""
from pathlib import Path
import json,collections
root=json.loads(Path('/etc/hccl_rootinfo.json').read_text())
topo=json.loads(Path(root['topo_file_path']).read_text())
edges=[]
def walk(x):
 if isinstance(x,dict):
  if 'local_a' in x and 'net_layer' in x:edges.append(x)
  for v in x.values():
   if isinstance(v,(dict,list)):walk(v)
 elif isinstance(x,list):
  for v in x:walk(v)
walk(topo)
groups={}
samples=[]
for e in edges:
 layer=str(e['net_layer'])
 a=e.get('local_a');ports=e.get('local_a_ports',[])
 if isinstance(a,int) and a<16:
  group=groups.setdefault(layer,{}).setdefault(str(a),[])
  entry={k:e[k] for k in ['link_type','topo_type','topo_instance_id','topo_attr','local_a_ports','local_b','local_b_ports','protocols'] if k in e}
  if entry not in group:group.append(entry)
print(json.dumps({'layers':dict(collections.Counter(str(e['net_layer']) for e in edges)),
 'layer1':groups.get('1',{}),'layer_keys':list(groups)}))
"""
remote=r"""
import subprocess,shlex,json
NODE64=NODE_PLACEHOLDER
command='docker exec deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote("import base64;exec(base64.b64decode("+repr(NODE64)+"))")
r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',command],capture_output=True,text=True,timeout=30)
assert r.returncode==0,'layer topology query failed'
print(r.stdout)
"""
remote=remote.replace('NODE_PLACEHOLDER',repr(base64.b64encode(node.encode()).decode()))
data=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=55))
root=Path('D:/project/moegaMoePod/benchMark测试/ep16-20261215-measure-v1')
(root/'layer1-links-evidence.json').write_text(json.dumps(data,indent=2),encoding='utf-8')
groups=[]
for k,v in sorted(data['layer1'].items(),key=lambda x:int(x[0])):
 if int(k)<8:
  groups.append({'local_id':int(k),'links':v})
out=json.dumps(dict(layers=data['layers'],local_devices=groups))
assert len(out.encode())<6500
print(out)
