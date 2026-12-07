"""Reuse validated dedicated-stream wheel for the aligned all-to-all matrix."""
import json,subprocess
from pathlib import Path
from transport import find_ssh
here=Path(__file__).resolve().parent
root='/root/deepep-build-validation/ubx-ep16-urma-topology-validation-b2fe7de-host81-v1'
pref=find_ssh('90.90.93.81')
for name in ['health.py','remote_urma_alltoall_clock_full.py']:
 p=subprocess.run([*pref,'cat > '+root+'/scripts/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=35)
 assert p.returncode==0,'Harness upload failed'
p=subprocess.run([*pref,'python3 '+root+'/scripts/remote_urma_alltoall_clock_full.py '+root+'/config.json'],capture_output=True,text=True,timeout=6100)
Path('alltoall-clock-full.stdout.log').write_text(p.stdout);Path('alltoall-clock-full.stderr.log').write_text(p.stderr)
assert p.returncode==0,'Aligned full matrix incomplete; inspect saved receipt and clock evidence without replay or signals'
d=json.loads(p.stdout);assert d['status']=='PASS' and d['completed_cases']==40
print(json.dumps(d,ensure_ascii=True,separators=(',',':')))
