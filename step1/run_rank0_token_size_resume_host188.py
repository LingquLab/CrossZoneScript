"""Reuse saved wheel after a diagnosed HCCL port collision; no signals."""
import json,subprocess
from pathlib import Path
from transport import find_ssh
here=Path(__file__).resolve().parent
root='/root/deepep-build-validation/ubx-ep16-urma-topology-validation-2130f90-host188-v1'
pref=find_ssh('90.90.93.188');scripts=root+'/sigterm-resume-scripts-v1'
p=subprocess.run([*pref,'mkdir '+scripts],capture_output=True,text=True,timeout=30)
assert p.returncode==0,'Fresh resume harness directory already exists or cannot be created; inspect before replay'
for name in ['health.py','remote_rank0_token_size_resume188.py']:
 p=subprocess.run([*pref,'cat > '+scripts+'/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=35)
 assert p.returncode==0
p=subprocess.run([*pref,'python3 '+scripts+'/remote_rank0_token_size_resume188.py '+root+'/config.json'],capture_output=True,text=True,timeout=3100)
Path('rank0-token-size-resume188.stdout.log').write_text(p.stdout);Path('rank0-token-size-resume188.stderr.log').write_text(p.stderr)
assert p.returncode==0,'Port-isolated pilot incomplete; inspect saved receipt without replay or signals'
d=json.loads(p.stdout);assert d['status']=='PASS' and d['completed_cases']==8
print(json.dumps(d,ensure_ascii=True,separators=(',',':')))
