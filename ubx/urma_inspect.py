import json, subprocess
from pathlib import Path
remote = r'''python3 - <<'PY2'
import json
from pathlib import Path
roots=sorted(Path('/root').glob('urma-bandwidth79-*'), key=lambda p:p.stat().st_mtime, reverse=True)
out=[]
for root in roots[:8]:
    item={'root':str(root)}
    receipt=root/'receipt.json'
    if receipt.exists():
        try:
            data=json.loads(receipt.read_text())
            item['receipt']={k:data.get(k) for k in ('phase','passed','error','npu_workload_launched','dependencies','binaries','occupancy_before','occupancy_after','results')}
        except Exception as e:
            item['receipt_error']=type(e).__name__+':'+str(e)
    for rel in ('configure.log','compile.log','within_4p.log','same_zone_across_4p.log'):
        p=root/rel
        if p.exists():
            lines=p.read_text(errors='replace').splitlines()
            item[rel]=lines[-12:]
    logs=list(root.glob('results/*-run/*/clock-calibration/local*.log'))+list(root.glob('results/*-run/*/rank*.log'))
    if logs:
        item['logs']={str(p.relative_to(root)):p.read_text(errors='replace').splitlines()[-8:] for p in logs[:12]}
    out.append(item)
candidates=['/root/ubx-ep16-urma-d595cca85ba8/source/third_party/TileXR','/root/ubx-ep16-urma-d595cca85ba8/source/dispatch/dispatch-release/third_party/TileXR','/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-source']
print(json.dumps({'candidates':[{"path":p,"exists":Path(p).exists(),"git":Path(p,'\.git').exists(),"marker":(Path(p)/".ubx-clock-revision").read_text().strip() if (Path(p)/".ubx-clock-revision").exists() else None} for p in candidates], 'roots':out},separators=(',',':')))
PY2'''
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.79',remote],capture_output=True,text=True,timeout=120)
print(p.stdout.strip() or json.dumps({'ssh_exit':p.returncode,'stderr':p.stderr[-1000:]}))
raise SystemExit(p.returncode)
