import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from shared_jetty48_abcabc_wqe16_run import SSH, STAGE, REVISION

state=json.loads((STAGE/'shared-jetty48-abcabc-wqe16-deploy-state.json').read_text())
assert state['remote']=='/root/ubx79-shared48-abcabc-6551c92-LvIJl2iG' and state['revision']==REVISION
script=Path(__file__).with_name('shared48_abcabc_resume_server.py').read_bytes()
p=subprocess.run(SSH+['root@90.90.93.79','python3 -u -'],input=script,capture_output=True,timeout=860)
log=STAGE/('shared-abcabc-resume-'+datetime.now().strftime('%Y%m%dT%H%M%S')+'.log')
log.write_bytes(p.stdout+p.stderr)
if p.returncode:
    sys.stderr.write((p.stdout[-850:]+b'\n'+p.stderr[-1700:]).decode(errors='replace'))
    raise SystemExit(p.returncode)
v=json.loads(p.stdout.splitlines()[-1])
assert v['requested_case_passed'] and v['revision']==REVISION and len(v['cases'])==1
assert len(json.dumps(v))<12000
print(json.dumps(v))
