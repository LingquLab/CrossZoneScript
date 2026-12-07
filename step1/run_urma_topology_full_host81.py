"""Reuse passing immutable URMA pilot artifact for the requested full matrix."""
import json,subprocess,sys
from pathlib import Path
from transport import find_ssh
here=Path(__file__).resolve().parent
cfg=dict(root='/root/deepep-build-validation/ubx-ep16-urma-topology-validation-0658a17-host81-v1',host='90.90.93.81')
pref=find_ssh(cfg['host'])
for name in ['health.py','remote_urma_topology_full.py']:
 p=subprocess.run([*pref,'cat > '+cfg['root']+'/scripts/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=35)
 assert p.returncode==0,'Full-matrix harness upload failed'
p=subprocess.run([*pref,'python3 '+cfg['root']+'/scripts/remote_urma_topology_full.py '+cfg['root']+'/config.json'],capture_output=True,text=True,timeout=4900)
Path('urma-topology-full.stdout.log').write_text(p.stdout);Path('urma-topology-full.stderr.log').write_text(p.stderr)
assert p.returncode==0,'Full matrix incomplete; inspect saved receipt and active state without replay or signals'
d=json.loads(p.stdout);assert d['status']=='PASS' and d['completed_cases']==120
text=json.dumps(d,ensure_ascii=True,separators=(',',':'));assert len(text.encode())<3200
print(text)
