"""Resume bootstrap-only pilot failure with an explicit TCP scheme; no rebuild."""
import json,subprocess
from pathlib import Path
from transport import find_ssh
root='/root/deepep-build-validation/ubx-ep16-urma-topology-validation-a4adfb1-host81-v1'
here=Path(__file__).resolve().parent
remote=root+'/resume-scripts-topology-v1'
r={'status':'FAIL','root':root,'host':'90.90.93.81','build_reexecuted':False}
try:
 pref=find_ssh(r['host'])
 p=subprocess.run([*pref,'mkdir '+remote],capture_output=True,text=True,timeout=30);assert p.returncode==0,'Resume folder exists or unavailable; inspect before continuation'
 for name in ('health.py','remote_urma_topology_configured.py'):
  p=subprocess.run([*pref,'cat > '+remote+'/'+name],input=(here/name).read_text(),capture_output=True,text=True,timeout=30);assert p.returncode==0,'Resume upload failed'
 p=subprocess.run([*pref,'python3 '+remote+'/remote_urma_topology_configured.py '+root+'/config.json'],capture_output=True,text=True,timeout=3100)
 Path('urma-pilot-configured.saved-stdout.txt').write_text(p.stdout);Path('urma-pilot-configured.saved-stderr.txt').write_text(p.stderr)
 assert p.returncode==0,'Bootstrap resume incomplete; inspect saved receipt without replay'
 d=json.loads(p.stdout);r.update(d);assert d['status']=='PASS',d.get('error','Pilot failed')
except Exception as exc:r['error']=str(exc)[-240:]
Path('urma-pilot-configured-result.json').write_text(json.dumps(r,indent=2))
s=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(s.encode())<3100;print(s)
raise SystemExit(0 if r['status']=='PASS' else 1)
