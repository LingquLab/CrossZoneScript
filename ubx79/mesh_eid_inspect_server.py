"""只读读取当前实验 RootInfo 及 Mesh 拓扑的结构，不初始化设备。"""
import json
from pathlib import Path
root=Path('/root/ubx79-74a12b6-KT2oHFa3')
latest=json.loads((root/'fresh-rootinfo-latest.json').read_text())
path=Path(latest['rootinfo'])
data=json.loads(path.read_text())
def structure(v,depth=0):
    if depth>=3:return dict(type=type(v).__name__,length=len(v)) if isinstance(v,(dict,list)) else type(v).__name__
    if isinstance(v,dict):return {k:structure(x,depth+1) for k,x in list(v.items())[:20]}
    if isinstance(v,list):return dict(length=len(v),first=structure(v[0],depth+1) if v else None)
    return type(v).__name__
out=dict(read_only=True,rootinfo=str(path),structure=structure(data))
# 输出解析器中路由字段的定义片段，仅限公开源码及路径字段。
source=root/'TileXR-urma/src/comm'
candidates=[p for p in source.rglob('*root*info*') if p.suffix in ('.h','.cpp')]
parts=[]
for p in candidates[:4]:
    text=p.read_text()
    for term in ('ResolveUDMATopologyEid','topo_path','topoPath','port_count'):
        at=text.find(term)
        if at>=0:parts.append(dict(file=str(p),term=term,snippet=text[max(0,at-100):at+1200]))
out['parser']=parts[:7]
# 拓扑路径从 RootInfo 本身读取，避免猜测物理端口含义。
paths=[]
def walk(v):
    if isinstance(v,dict):
        for k,x in v.items():
            if 'topo' in k.lower() and isinstance(x,str):paths.append(x)
            walk(x)
    elif isinstance(v,list):
        for x in v:walk(x)
walk(data)
out['topology_paths']=paths
for q in paths[:2]:
    f=Path(q)
    if not f.is_absolute():f=path.parent/f
    if f.is_file():
        raw=f.read_text()
        try:top=json.loads(raw)
        except ValueError:
            out['topology_lines']=raw.splitlines()[:12]
        else:out['topology_structure']=structure(top)
txt=json.dumps(out)
assert len(txt.encode())<12000
print(txt)
