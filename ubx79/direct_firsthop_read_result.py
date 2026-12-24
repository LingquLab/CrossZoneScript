import json
from pathlib import Path
roots=sorted(Path('/root').glob('ubx79-direct-firsthop48-*'),key=lambda p:p.stat().st_mtime,reverse=True)
found=[]
for root in roots:
    for f in root.rglob('verified-direct-firsthop-result.json'):
        try:
            d=json.loads(f.read_text())
            if d.get('requested_case_passed'):
                found.append((f.stat().st_mtime,f,d))
        except (OSError,ValueError):
            pass
assert found,'No completed direct-first-hop result was found'
_,path,d=max(found,key=lambda x:x[0])
assert len(d.get('cases',[]))==1 and d['cases'][0]['system']['bytes']==88551424
out=dict(read_only=True,result_path=str(path),revision=d.get('revision'),requested_case_passed=True,
    artifact_sha256=d.get('artifact_sha256'),tokens_per_wqe=d.get('tokens_per_wqe'),clos_shared_jettys_per_rank=d.get('clos_shared_jettys_per_rank'),
    traffic_mode=d.get('traffic_mode'),direct_first_hop_only=d.get('direct_first_hop_only'),cases=d['cases'])
assert len(json.dumps(out).encode())<24000
print(json.dumps(out))
