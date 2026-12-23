"""只读解析 RootInfo 的端口/EID 记录及拓扑边，不初始化设备。"""
import json,hashlib,re
from pathlib import Path
base=Path('/root/ubx79-74a12b6-KT2oHFa3')
rootfile=Path(json.loads((base/'fresh-rootinfo-latest.json').read_text())['rootinfo'])
root=json.loads(rootfile.read_text())
topofile=Path(root['topo_file_path']);topo=json.loads(topofile.read_text())
parser=(base/'TileXR-urma/src/comm/udma/tilexr_udma_root_info.cpp').read_text()
# 先导出精确字段定义和一张卡的端点记录，避免自行猜测端口与 EID 的关系。
a=parser.index('bool ParseUDMARootInfoJson')
b=parser.index('bool ParseUDMATopologyJson',a)
part=parser[a:b]
pick=[]
for line in part.splitlines():
    if any(t in line for t in ('FindMember','CollectObjects','portToEid','portCount','eidBy','eidIndex','localPorts','portList','eidObjects','portObjects')):
        pick.append(line)
ranks=root['rank_list']
devices=[dict(device_id=r['device_id'],local_id=r['local_id']) for r in ranks]
out=dict(read_only=True,rootinfo=str(rootfile),rootinfo_sha256=hashlib.sha256(rootfile.read_bytes()).hexdigest(),
 topology=str(topofile),topology_sha256=hashlib.sha256(topofile.read_bytes()).hexdigest(),
 rank0=ranks[0],device_local_map=devices,parser_fields=pick[:70],
 edges_from_first_local=[e for e in topo['edge_list'] if ranks[0]['local_id'] in (e.get('local_a'),e.get('local_b'))])
txt=json.dumps(out)
assert len(txt.encode())<12500
print(txt)
