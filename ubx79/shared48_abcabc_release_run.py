import json
from pathlib import Path
import subprocess
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE,REVISION
state=json.loads((STAGE/'shared-jetty48-abcabc-wqe16-deploy-state.json').read_text())
assert state['revision']==REVISION and state['remote']=='/root/ubx79-shared48-abcabc-6551c92-LvIJl2iG'
p=subprocess.run(SSH+['root@90.90.93.79','python3 -B -'],input=Path(__file__).with_name('shared48_abcabc_release_server.py').read_bytes(),capture_output=True,timeout=125)
(STAGE/'shared48-abcabc-release-01.log').write_bytes(p.stdout+p.stderr)
if p.returncode: raise SystemExit('SSH release exit '+str(p.returncode)+' '+p.stderr[-600:].decode(errors='replace'))
v=json.loads(p.stdout)
assert len(json.dumps(v))<10000
print(json.dumps(v))
