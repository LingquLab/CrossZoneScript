"""Allowlisted artifacts from one successfully exited, scoped direction case."""
import json
from pathlib import Path
import sys

root,name,kind,node=Path(sys.argv[1]),sys.argv[2],sys.argv[3],int(sys.argv[4])
assert node in (0,1) and kind in ('mem','urma')
assert '/' not in name and '\\' not in name
output=root/name
state=json.loads((root/(name+'-state.json')).read_text())
assert state['status']=='EXITED' and state['exit']==0
files={}
for rank in range(node*8,node*8+8):
    folder=output/('rank%02d'%rank)
    names=['manifest.json','summary.json','rounds.jsonl','progress.json']
    if kind=='mem':names+=['layouts.json']
    if rank==0:
        names += [('%s-peer%02d'%('hccl_exact',p) if kind=='mem' else 'peer%02d-lane0'%p)+suffix
                  for p in range(8,16) for suffix in ['.perfetto.json','-profile.json']]
    for filename in names:
        p=folder/filename
        assert p.stat().st_size<2*1024*1024
        files[str(p.relative_to(output))]=p.read_text()
assert sum(len(v.encode()) for v in files.values())<12*1024*1024
print(json.dumps(dict(node=node,files=files)))
