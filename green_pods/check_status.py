"""One-shot read-only all-Pod occupancy check using the deployed checker."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import deploy_status

REMOTE=r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,pathlib,subprocess,time
HOSTS=HOSTS_VALUE
OWNERSHIP=OWNERSHIP_VALUE
stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
logs=pathlib.Path('/home/hzy/npu-status/results')/('status-'+stamp)
logs.mkdir(parents=True,exist_ok=True)
began=time.monotonic()
p=subprocess.run(['/home/hzy/check-npu-status.sh'],capture_output=True,text=True,timeout=40)
(logs/'checker.json').write_text(p.stdout);(logs/'checker.stderr.log').write_text(p.stderr)
assert p.returncode in (0,1,3),'Invalid checker exit'
r=json.loads(p.stdout)
assert len(r['environments'])==16 and r['summary']['devices']==128
assert p.returncode=={'idle':0,'busy':1,'indeterminate':3}[r['status']]
scan_elapsed=round(time.monotonic()-began,3)
by_name={h['name']:h for h in HOSTS}
partial=[]
for row in r['environments']:
    busy=[d['id'] for d in row['devices'] if d['state']=='busy']
    if 0<len(busy)<8:partial.append((by_name[row['name']],busy))
def inspect(item):
    host,devices=item
    source=OWNERSHIP.replace('DEVICES_VALUE',repr(devices)).replace('STAMP_VALUE',repr('status-'+stamp))
    try:
        p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-p',str(host.get('port',22)),'root@'+host['host'],'python3 -'],input=source,capture_output=True,text=True,timeout=65)
        return dict(host=host['host'],devices=devices,exit_code=p.returncode,evidence='/home/hzy/npu-status/results/status-'+stamp+'/partial-ownership.json')
    except subprocess.TimeoutExpired:return dict(host=host['host'],devices=devices,error='ownership_probe_timed_out')
with ThreadPoolExecutor(max_workers=16) as pool:ownership=list(pool.map(inspect,partial))
rows=[]
for row in r['environments']:
    host=by_name[row['name']]
    rows.append(dict(host=host['host'],pod=host['name'].rsplit('-',1)[0],status=row['status'],devices=[dict(id=d['id'],state=d['state']) for d in row['devices']]))
result=dict(stage='all_pods_current_occupancy_checked',pass_=True,observed_at_utc=datetime.now(timezone.utc).isoformat(),checker_exit_code=p.returncode,summary=r['summary'],scan_elapsed_seconds=scan_elapsed,pod_summary=r['pod_summary'],idle_whole_hosts=r['idle_whole_hosts'],enough_whole_hosts_for_64p=r['enough_whole_hosts_for_64p'],environments=rows,partial_occupancy_evidence=ownership,result_dir=str(logs),npu_operator_launched=False,processes_signalled=False,resources_reserved=False)
(logs/'summary.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
'''

def main():
    config=json.loads((Path(__file__).parent/'status_payload/all-pods-env-list.json').read_text())
    source=REMOTE.replace('HOSTS_VALUE',repr(config['environments'])).replace('OWNERSHIP_VALUE',repr(deploy_status.OWNERSHIP))
    compile(source,'status_bastion','exec')
    candidate=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(candidate) if candidate.is_file() else shutil.which('ssh')
    work=Path('D:/7_server_check/crose-zone/pods-current-status-948612e9')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    work.mkdir(parents=True,exist_ok=True)
    p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-p','8120','root@7.221.134.132','python3 -'],input=source,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=125)
    (work/'stdout.json').write_text(p.stdout,encoding='utf-8');(work/'stderr.log').write_text(p.stderr,encoding='utf-8')
    assert p.returncode==0,'Status probe failed; saved output in '+str(work)
    result=json.loads(p.stdout);result['pc_state_path']=str(work/'stdout.json');print(json.dumps(result))

if __name__=='__main__':main()
