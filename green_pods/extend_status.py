"""Extend the validated deployment to all 16 hosts and verify a real 128-device scan."""
import base64
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import deploy_status


def main():
    here=Path(__file__).parent;payload=here/'status_payload'
    files={p.relative_to(payload).as_posix():dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest(),data=base64.b64encode(p.read_bytes()).decode()) for p in payload.rglob('*') if p.is_file()}
    hosts=json.loads((payload/'all-pods-env-list.json').read_text())['environments']
    assert len(hosts)==16 and sum(h['port']==2222 for h in hosts)==1
    remote=deploy_status.REMOTE
    remote=remote.replace("target=(base/'check-podc-status.sh') if name=='check-podc-status.sh' else root/name", "target=base/name if name in ('check-podc-status.sh','check-npu-status.sh') else root/name")
    remote=remote.replace("p=subprocess.run(['/home/hzy/check-podc-status.sh']", "p=subprocess.run(['/home/hzy/check-npu-status.sh']")
    remote=remote.replace("status['summary']['environments']==8 and status['summary']['devices']==64", "status['summary']['environments']==16 and status['summary']['devices']==128")
    remote=remote.replace("len(status['environments'])==8", "len(status['environments'])==16")
    remote=remote.replace('incomplete Pod-C coverage','incomplete 128-device coverage').replace('podc_status_deployed_and_validated','all_pods_status_deployed_and_validated')
    remote=remote.replace("safe_to_use=status['safe_to_use'],environments=status['environments']", "safe_to_use=status['safe_to_use'],environments=status['environments'],pod_summary=status['pod_summary'],idle_whole_hosts=status['idle_whole_hosts'],enough_whole_hosts_for_64p=status['enough_whole_hosts_for_64p']")
    source=remote.replace('FILES_VALUE',repr(files),1).replace('HOSTS_VALUE',repr(hosts),1).replace('CHECK_VALUE',repr(deploy_status.OWNERSHIP),1)
    compile(source,'extend_status','exec')
    candidate=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(candidate) if candidate.is_file() else shutil.which('ssh')
    work=Path('D:/7_server_check/crose-zone/all-pods-status-deploy-948612e9')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ');work.mkdir(parents=True,exist_ok=True)
    p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-p','8120','root@7.221.134.132','python3 -'],input=source,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=210)
    (work/'stderr.log').write_text(p.stderr,encoding='utf-8');(work/'stdout.json').write_text(p.stdout,encoding='utf-8')
    assert p.returncode==0,'Extension/check failed; see green-local logs in '+str(work)
    result=json.loads(p.stdout);result['state_path']=str(work/'deployment-result.json');Path(result['state_path']).write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result));return 0 if result['pass_'] else 1


if __name__=='__main__':raise SystemExit(main())
