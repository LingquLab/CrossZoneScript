# Copyright (c) 2026 TileXR Project.
# 核对现有拓扑的邻接关系、层级与留存 HCCL 的设备/模式覆盖，不运行通信测试。
from collections import Counter
import json
from pathlib import Path

config=Path('/root/ubx-ep16-urma-79-topology/hccl_rootinfo.json')
document=json.loads(config.read_text())
path=Path(document['topo_file_path'])
topo=json.loads(path.read_text())
neighbors={i:set() for i in range(16)}; shapes=Counter(); samples=[]
def visit(value):
    if isinstance(value,dict):
        if 'local_a' in value and 'local_b' in value:
            a=int(value['local_a']); b=int(value['local_b'])
            if a in neighbors and b in neighbors and a!=b:
                neighbors[a].add(b); neighbors[b].add(a)
            shape={key:value.get(key) for key in ('net_layer','topo_type','link_type','protocols')}
            shapes[json.dumps(shape,sort_keys=True)]+=1
            if a==0 or b==0:
                samples.append(dict(local_a=a,local_b=b,port_count_a=len(value.get('local_a_ports',[])),port_count_b=len(value.get('local_b_ports',[])),**shape))
        for child in value.values(): visit(child)
    elif isinstance(value,list):
        for child in value: visit(child)
visit(topo)
unseen=set(neighbors); components=[]
while unseen:
    pending=[min(unseen)]; component=set()
    while pending:
        node=pending.pop()
        if node in component: continue
        component.add(node); pending.extend(neighbors[node]-component)
    unseen-=component; components.append(sorted(component))
base=Path('/root/ubx-firsttwo-8313b9fb95d0/hccl-environment-qualification')
attempt=json.loads((base/'attempt.json').read_text()); result=json.loads((base/'result.json').read_text())
covered={key:attempt.get(key) for key in ('host','physical_devices','mode','cann','visible_count','sha256')}
rows=result.get('success_rows')
outcome={key:result.get(key) for key in ('exit','timed_out','seconds')}
outcome['success_rows']=len(rows) if isinstance(rows,list) else rows
print(json.dumps(dict(stage='lab_topology_audit',topology_path=str(path),components=components,
 neighbors=[dict(local_id=i,peers=sorted(peers)) for i,peers in neighbors.items()],
 edge_groups=[dict(shape=json.loads(key),count=count) for key,count in shapes.items()],
 local0_edges=samples[:20],retained_qualification=dict(attempt=covered,result=outcome))))
