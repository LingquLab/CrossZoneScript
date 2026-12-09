"""Read saved context probe status only."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
CODE=r'''
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-host84-context-probe-minute-v1');p=root/'receipt.json'
r=dict(read_only=True,device_launch=False,test_reexecuted=False,receipt_exists=p.is_file())
if p.is_file():
 d=json.loads(p.read_text());r['probe']={k:d.get(k) for k in ['host','status','device_launch','kind','busy_or_unknown','interval_seconds','occupancy_checks']}
 r['passed_devices']=[x['device'] for x in d.get('checks',[]) if x['status']=='PASS']
 r['failed_checks']=[x for x in d.get('checks',[]) if x['status']!='PASS']
s=json.dumps(r,separators=(',',':'));assert len(s.encode())<=4096;print(s)
'''
q=subprocess.run([*ssh,'python3 -'],input=CODE,capture_output=True,text=True,timeout=60)
Path('minute-context-read.stdout.log').write_text(q.stdout);Path('minute-context-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Saved probe read failed';assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
