"""Reuse built candidate after bootstrap failure; preserve prior run artifacts."""
import json,subprocess,sys
from pathlib import Path
from transport import find_ssh
root='/root/deepep-build-validation/ubx-ep16-group4-largebs-b6d6e58-host81-v1'
here=Path(__file__).resolve().parent
remote=root+'/resume-scripts-rendezvous-v1'
r={'status':'FAIL','host':'90.90.93.81','root':root,'build_reexecuted':False}
try:
 pref=find_ssh(r['host'])
 p=subprocess.run([*pref,'mkdir '+remote],capture_output=True,text=True,timeout=30)
 assert p.returncode==0,'Fresh resume script directory unavailable; inspect before replay'
 for name in ['health.py','reference.py','npu_group4_ab_verify.py','npu_group4_largebs_bench.py','npu_group4_largebs_verify.py','remote_group4_largebs_resume.py']:
  p=subprocess.run([*pref,'cat > '+remote+'/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=35)
  assert p.returncode==0,'Resume harness upload failed: '+name
 p=subprocess.run([*pref,'python3 '+remote+'/remote_group4_largebs_resume.py '+root+'/config.json'],capture_output=True,text=True,timeout=5500)
 Path('largebs-resume.saved-stdout.txt').write_text(p.stdout);Path('largebs-resume.saved-stderr.txt').write_text(p.stderr)
 assert p.returncode==0,'Resume gate failed; inspect saved receipt before continuation'
 d=json.loads(p.stdout);r.update(d);assert d['status']=='PASS',d.get('error','Gate failed')
except Exception as e:r['error']=str(e)[-250:]
Path('largebs-resume-result.json').write_text(json.dumps(r,indent=2))
s=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(s.encode())<5200;print(s)
sys.exit(0 if r['status']=='PASS' else 1)
