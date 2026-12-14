"""Prepare and verify runtime first, then run the autonomous two-hour campaign."""
import base64
import json
from pathlib import Path
import shutil
import subprocess

import run_group

PREVIOUS='20261214T155617391815Z-m128-bs32-baseline-prestarted'


def source():
    code=run_group.source(32)
    before="assert state['stage'] in ['ready','group_complete','benchmark_complete'],'Inspect previous active/failed group before any retry'"
    after="assert state['stage']=='stopped_case_failure' and state['active_case']['run_id']=="+repr(PREVIOUS)+",'Inspect unexpected prior campaign state'"
    assert code.count(before)==1;code=code.replace(before,after)
    budget=''' from datetime import datetime,timedelta,timezone
 started=datetime.now(timezone.utc)
 with (assets/'two-hour-campaign-once.json').open('x') as stream:
  json.dump(dict(previous_run=PREVIOUS_VALUE,started_at_utc=started.isoformat(),deadline_utc=(started+timedelta(seconds=7200)).isoformat()),stream)
'''.replace('PREVIOUS_VALUE',repr(PREVIOUS))
    code=code.replace(' def one(host):',budget+' def one(host):',1)
    server=(Path(__file__).parent/'bounded_campaign_server.py').read_bytes()
    before=" p=subprocess.run(['python3','-B',str(root/'run_server.py'),'32'],capture_output=True,text=True,timeout=4700)"
    assert code.count(before)==1
    after=" (root/'bounded_campaign_server.py').write_bytes(base64.b64decode("+repr(base64.b64encode(server).decode())+"))\n p=subprocess.run(['python3','-B',str(root/'bounded_campaign_server.py')],capture_output=True,text=True,timeout=7350)"
    return code.replace(before,after)


if __name__=='__main__':
    ssh=Path('C:/Windows/System32/OpenSSH/ssh.exe')
    p=subprocess.run([str(ssh) if ssh.is_file() else shutil.which('ssh'),'-T','-o','BatchMode=yes',
        '-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3',
        '-p','8120','root@7.221.134.132','python3 -B -'],input=source(),capture_output=True,text=True,
        encoding='utf-8',errors='replace',timeout=7500)
    assert p.returncode==0,'Campaign interrupted; inspect saved state before replay: '+p.stderr[-1600:]
    result=json.loads(p.stdout)
    run_group.WORK.mkdir(parents=True,exist_ok=True)
    (run_group.WORK/'two-hour-campaign-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    payload=json.dumps(result);assert len(payload.encode())<60000
    print(payload)
    raise SystemExit(0 if result.get('pass_') else 1)
