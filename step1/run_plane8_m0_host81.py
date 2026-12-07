"""Run only M0 on .81 using a pinned existing wheel; no build or process cleanup."""
import json,subprocess,sys,time
from pathlib import Path
from transport import find_ssh
here=Path(__file__).resolve().parent
run='/root/deepep-build-validation/ubx-ep16-plane8-m0-host81-'+str(time.time_ns())
scripts=run+'-scripts'
pref=find_ssh('90.90.93.81')
p=subprocess.run([*pref,'mkdir '+scripts],capture_output=True,text=True,timeout=30)
assert p.returncode==0,'Isolated script directory creation failed'
for name in ['health.py','npu_plane8_m0.py','remote_plane8_m0.py']:
 p=subprocess.run([*pref,'cat > '+scripts+'/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=30)
 assert p.returncode==0,'Script upload failed: '+name
Path('plane8-m0-selected.json').write_text(json.dumps(dict(host='90.90.93.81',run=run,scripts=scripts)))
p=subprocess.run([*pref,'python3 '+scripts+'/remote_plane8_m0.py '+run],capture_output=True,text=True,timeout=1870)
Path('plane8-m0.stdout.log').write_text(p.stdout);Path('plane8-m0.stderr.log').write_text(p.stderr)
assert p.returncode==0,'M0 incomplete; inspect saved receipt without replay; never signal occupants'
d=json.loads(p.stdout);assert d['status']=='PASS'
s=json.dumps(d,ensure_ascii=True,separators=(',',':'));assert len(s.encode())<3100;print(s)
