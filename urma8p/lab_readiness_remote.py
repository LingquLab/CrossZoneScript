# Copyright (c) 2026 TileXR Project.
# 仅读取实验机的设备空闲状态、RootInfo 端口数量及拓扑连通分量，不启动算子。
from collections import Counter
import json
import os
from pathlib import Path
import subprocess

result=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
assert result.returncode==0
config=Path('/root/ubx-ep16-urma-79-topology/hccl_rootinfo.json')
document=json.loads(config.read_text())
topology=Path(document['topo_file_path'])
assert topology.is_absolute() and topology.is_file() and topology.stat().st_size<1048576
ranks=[]
def collect_ranks(value):
    if isinstance(value,dict):
        if 'device_id' in value:
            counts=Counter()
            def addresses(child):
                if isinstance(child,dict):
                    if child.get('addr_type')=='EID': counts[len(child.get('ports',[]))]+=1
                    for item in child.values(): addresses(item)
                elif isinstance(child,list):
                    for item in child: addresses(item)
            addresses(value)
            ranks.append(dict(device_id=value['device_id'],local_id=value.get('local_id'),eid_port_count_histogram=dict(counts)))
        for child in value.values(): collect_ranks(child)
    elif isinstance(value,list):
        for child in value: collect_ranks(child)
collect_ranks(document)
neighbors={int(rank['local_id']):set() for rank in ranks}
def collect_edges(value):
    if isinstance(value,dict):
        if 'local_a' in value and 'local_b' in value:
            a=int(value['local_a']); b=int(value['local_b'])
            if a in neighbors and b in neighbors and a!=b:
                neighbors[a].add(b); neighbors[b].add(a)
        for child in value.values(): collect_edges(child)
    elif isinstance(value,list):
        for child in value: collect_edges(child)
collect_edges(json.loads(topology.read_text()))
subset=set(range(8))
index=Path('/root/ubx-ep16-urma-79-topology/retained-evidence-index.json')
records=json.loads(index.read_text()).get('records',[]) if index.is_file() else []
print(json.dumps(dict(stage='lab_readiness',hostname=os.uname().nodename,cann=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()),
 idle_device_count=result.stdout.count('No running processes found in NPU'),rootinfo_path=str(config),topology_path=str(topology),ranks=ranks,
 subset0_7_degrees=[dict(local_id=i,neighbors_in_subset=len(neighbors.get(i,set())&subset),total_neighbors=len(neighbors.get(i,set()))) for i in range(8)],
 retained_records=[dict(path=r.get('path'),keys=r.get('keys'),evidence_count=len(r.get('evidence',[]))) for r in records[:8]])))
