"""Read source schema and relevant physical device links, without NPU allocation."""
import base64
import json
from pathlib import Path
from auth import run_jump

node = r"""
from pathlib import Path
import json
root=json.loads(Path('/etc/hccl_rootinfo.json').read_text())
rank_list=root.get('rank_list',[])
ranks=[]
safe={'rank_id','rank','device_id','local_id','server_id','super_device_id','super_pod_id','super_node_id'}
for entry in rank_list[:64]:
    if isinstance(entry,dict):
        ranks.append({k:v for k,v in entry.items() if k in safe and isinstance(v,(str,int,float,bool))})
topo=json.loads(Path(root['topo_file_path']).read_text())
edges=[];devices=[]
def walk(x):
    if isinstance(x,dict):
        if 'local_a' in x:
            edges.append({k:x[k] for k in ['net_layer','link_type','topo_type','topo_instance_id','topo_attr','local_a','local_a_ports','local_b','local_b_ports','protocols'] if k in x})
        if 'local_id' in x:
            devices.append({k:v for k,v in x.items() if isinstance(v,(str,int,float,bool)) and not any(w in k.lower() for w in ['password','token','key'])})
        for v in x.values():
            if isinstance(v,(dict,list)):walk(v)
    elif isinstance(x,list):
        for v in x:walk(v)
walk(topo)
print(json.dumps(dict(root_rank_count=root.get('rank_count'),root_rank_keys=list(rank_list[0]) if rank_list and isinstance(rank_list[0],dict) else [],
 rank_map=ranks[:20],device_rows=devices[:16],sample_edges=edges[:6],
 root_schema=list(topo)[:12])))
"""
remote = r"""
import json,subprocess,shlex,concurrent.futures
NODE64=NODE_PLACEHOLDER
def query(i):
    command='docker exec deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote("import base64;exec(base64.b64decode("+repr(NODE64)+"))")
    r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],capture_output=True,text=True,timeout=25)
    return dict(node=i,result=json.loads(r.stdout) if r.returncode==0 else dict(exit=r.returncode))
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as p:print(json.dumps(list(p.map(query,[0,1]))))
"""
remote=remote.replace('NODE_PLACEHOLDER',repr(base64.b64encode(node.encode()).decode()))
result=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=65))
folder=Path('D:/project/moegaMoePod/benchMark测试/ep16-20261215-measure-v1')
(folder/'topology-links-evidence.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
# Return only node0 edge schema. Both nodes' files stay local for follow-up.
out={'nodes':[{'node':r['node'],'root_rank_count':r['result'].get('root_rank_count'),'rank_map':r['result'].get('rank_map'),'device_rows':r['result'].get('device_rows')} for r in result],
     'sample_edges':result[0]['result'].get('sample_edges')}
text=json.dumps(out)
if len(text.encode())>6500:
    out['sample_edges']=out['sample_edges'][:2]
    text=json.dumps(out)
assert len(text.encode())<6500
print(text)
