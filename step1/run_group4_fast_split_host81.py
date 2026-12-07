"""Reuse6113ddc wheel; isolated FM20/21/22 qualification with no build/replay."""
import json,subprocess,sys,time
from pathlib import Path
from transport import find_ssh
here=Path(__file__).resolve().parent
run='/root/deepep-build-validation/ubx-ep16-group4-fast-split-host81-'+str(time.time_ns());scripts=run+'-scripts'
pref=find_ssh('90.90.93.81')
p=subprocess.run([*pref,'mkdir '+scripts],capture_output=True,text=True,timeout=30);assert p.returncode==0,'Fresh scripts directory creation failed'
for name in ['health.py','reference.py','npu_group4_fast_verify.py','npu_group4_fast_plan_bench.py','remote_group4_fast_split_gate.py']:
 p=subprocess.run([*pref,'cat > '+scripts+'/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=30)
 assert p.returncode==0,'Upload failed: '+name
Path('group4-fast-split-selected.json').write_text(json.dumps(dict(host='90.90.93.81',run=run,scripts=scripts)))
p=subprocess.run([*pref,'python3 '+scripts+'/remote_group4_fast_split_gate.py '+run],capture_output=True,text=True,timeout=1900)
Path('group4-fast-split.stdout.log').write_text(p.stdout);Path('group4-fast-split.stderr.log').write_text(p.stderr)
assert p.returncode==0,'FM split gate incomplete; inspect saved receipt without replay; never signal occupants'
d=json.loads(p.stdout);assert d['status']=='PASS';s=json.dumps(d,ensure_ascii=True,separators=(',',':'));assert len(s.encode())<3100;print(s)
