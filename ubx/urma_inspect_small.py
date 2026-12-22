import json, subprocess
from pathlib import Path
remote = r'''python3 - <<'PY2'
import json
from pathlib import Path
roots=sorted(Path('/root').glob('urma-bandwidth79-*'),key=lambda p:p.stat().st_mtime,reverse=True)
for root in roots:
    receipt=root/'receipt.json'
    if not receipt.exists(): continue
    try:d=json.loads(receipt.read_text())
    except Exception:continue
    if d.get('revision')!='74a12b68dd199f8116328608b641586f61231299':continue
    out={'root':str(root),'phase':d.get('phase'),'passed':d.get('passed'),'error':d.get('error'),'npu_workload_launched':d.get('npu_workload_launched'),'occupancy_before':d.get('occupancy_before'),'occupancy_after':d.get('occupancy_after'),'result_paths':list(d.get('results',{}))}
    for rel in ('configure.log','compile.log','within_4p.log','same_zone_across_4p.log'):
        p=root/rel
        if p.exists():out[rel]=p.read_text(errors='replace').splitlines()[-8:]
    logs=list(root.glob('results/*-run/*/clock-calibration/local*.log'))+list(root.glob('results/*-run/*/rank*.log'))
    out['worker_logs']={str(p.relative_to(root)):p.read_text(errors='replace').splitlines()[-5:] for p in logs[:8]}
    print(json.dumps(out,separators=(',',':')));break
else: print(json.dumps({'found':False}))
PY2'''
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.79',remote],capture_output=True,text=True,timeout=120)
print(p.stdout.strip() or json.dumps({'ssh_exit':p.returncode,'stderr':p.stderr[-500:]}))
raise SystemExit(p.returncode)
