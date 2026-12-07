"""Resume only incomplete mask3 tail and paired profiling; preserve prior receipts."""
import json,subprocess,sys,time
from pathlib import Path
from transport import find_ssh
here=Path(__file__).resolve().parent
root='/root/deepep-build-validation/ubx-ep16-pair2-control-6ed95cb-host81-v1'
pref=find_ssh('90.90.93.81')
remote=root+'/resume-scripts-'+str(time.time_ns())
p=subprocess.run([*pref,'mkdir '+remote],capture_output=True,text=True,timeout=30)
assert p.returncode==0,'Fresh resume scripts directory failed'
for name in ('health.py','reference.py','npu_pair2_strict_verify.py','pair2_strict_profile_analysis.py','npu_pair2_control_bench.py','npu_pair2_control_profile.py','remote_pair2_control_resume.py'):
 p=subprocess.run([*pref,'cat > '+remote+'/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=35)
 assert p.returncode==0,'Resume script upload failed: '+name
p=subprocess.run([*pref,'python3 '+remote+'/remote_pair2_control_resume.py '+root+'/config.json'],capture_output=True,text=True,timeout=2500)
Path('pair2-control-resume.stdout.log').write_text(p.stdout);Path('pair2-control-resume.stderr.log').write_text(p.stderr)
assert p.returncode==0,'Resume incomplete; inspect saved receipt before continuation'
r=json.loads(p.stdout);assert r['status']=='PASS'
text=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(text.encode())<3100;print(text)
