import json
from pathlib import Path
roots=sorted(Path('/root').glob('ubx79-direct-firsthop48-*'),key=lambda p:p.stat().st_mtime,reverse=True)
found=[]
for root in roots:
    for f in root.glob('six-peer-5-attempt-*/output/summary.json'):
        try:
            d=json.loads(f.read_text())
            if d.get('payload_verified') and d.get('worker_exit_checked') and d.get('system',{}).get('CLOS',{}).get('bytes')==88551424:
                found.append((f.stat().st_mtime,f,d))
        except (OSError,ValueError): pass
assert found,'No completed direct-first-hop summary was found'
_,path,d=max(found,key=lambda x:x[0])
out=dict(read_only=True,summary_path=str(path),experiment=d.get('experiment'),metric=d.get('metric'),warmup=d.get('warmup'),measured=d.get('measured'),
    traffic_mode=d.get('traffic_mode'),tokens_per_wqe=d.get('tokens_per_wqe'),clos_shared_jettys_per_rank=d.get('clos_shared_jettys_per_rank'),
    active_jettys_per_rank=d.get('active_jettys_per_rank'),system=d.get('system'),per_rank=d.get('per_rank'),
    payload_verified=d.get('payload_verified'),worker_exit_checked=d.get('worker_exit_checked'))
assert len(json.dumps(out).encode())<24000
print(json.dumps(out))
