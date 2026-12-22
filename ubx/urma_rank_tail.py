import json, subprocess
from pathlib import Path
remote=r'''python3 - <<'PY2'
import json
from pathlib import Path
roots=sorted(Path('/root').glob('urma-bandwidth79-*'),key=lambda p:p.stat().st_mtime,reverse=True)
for root in roots:
 r=root/'receipt.json'
 if not r.exists():continue
 try:d=json.loads(r.read_text())
 except:continue
 if d.get('revision')!='74a12b68dd199f8116328608b641586f61231299':continue
 out={'root':str(root),'phase':d.get('phase'),'occupancy_after':d.get('occupancy_after'),'logs':{}}
 for p in sorted(root.glob('results/*-run/*/rank*.log')):
  out['logs'][str(p.relative_to(root))]=p.read_text(errors='replace').splitlines()[-12:]
 print(json.dumps(out,separators=(',',':')));break
PY2'''
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.79',remote],capture_output=True,text=True,timeout=120)
print(p.stdout.strip() or json.dumps({'ssh_exit':p.returncode,'stderr':p.stderr[-500:]}));raise SystemExit(p.returncode)
