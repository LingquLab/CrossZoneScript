"""并行只读检查八机占用，以及主容器到 worker 的 SSH 执行位置。"""
import argparse
import concurrent.futures
import datetime
import json
from pathlib import Path
import subprocess

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--args-file',type=Path,required=True)
args=parser.parse_args()
assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
hosts=['141.61.54.180','141.61.54.176','141.61.54.172','141.61.54.168','141.61.54.220','141.61.54.216','141.61.54.212','141.61.54.208']
key=next(p for p in (Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa',Path.cwd()/'npass_id_rsa') if p.is_file())
checker=(Path(__file__).resolve().parents[1]/'arcvexa/diagnostics/check_npu_status.py').read_text(encoding='utf-8')
folder=Path('run/scripts')/('pr1-readiness-'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
folder.mkdir(parents=True)
remote='''import concurrent.futures,json,subprocess,sys
inventory=dict(version=1,defaults=dict(devices=list(range(8)),probe_timeout_seconds=12),environments=[dict(name=HOST,ssh='local')])
p=subprocess.run([sys.executable,'-B','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=60)
report=dict(host=HOST,occupancy_exit_code=p.returncode,read_only=True,npu_tests_run=False)
try:
    data=json.loads(p.stdout)
    report['safe_to_use']=p.returncode==0 and data.get('safe_to_use') is True
    report['occupancy_summary']=data['summary']
    report['devices']=[dict(id=d['id'],state=d['state']) for e in data['environments'] for d in e['devices']]
except Exception:
    report['safe_to_use']=False
    report['occupancy_error']='unrecognized_checker_output'
if HOST==HOSTS[0]:
    inner="""import concurrent.futures,json,subprocess
def probe(host):
    command=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=6','root@'+host,'test -f /.dockerenv']
    try:
        p=subprocess.run(command,capture_output=True,text=True,timeout=10)
        return dict(host=host,exit_code=p.returncode,target_is_container=p.returncode==0,ssh_connected=p.returncode in (0,1))
    except Exception as exc: return dict(host=host,error_type=type(exc).__name__)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool: rows=list(pool.map(probe,HOSTS))
print(json.dumps(rows))
"""
    program='HOSTS='+repr(HOSTS)+'\\n'+inner
    q=subprocess.run(['docker','exec','-i','deepep_test','bash','-lc','python3 -B -'],input=program.encode(),capture_output=True,timeout=30)
    report['container_peer_probe_exit_code']=q.returncode
    if q.returncode==0: report['container_peer_ssh']=json.loads(q.stdout)
    else: report['container_peer_probe_error']='read_saved_log'
print(json.dumps(report))
'''
def inspect(host):
    code='HOST='+repr(host)+'\nHOSTS='+repr(hosts)+'\nCHECKER='+repr(checker)+'\n'+remote
    command=['ssh','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=8','-i',str(key),'root@'+host,'python3 -B -']
    try:
        p=subprocess.run(command,input=code.encode(),capture_output=True,timeout=105)
        (folder/(host+'.log')).write_bytes(p.stdout+p.stderr)
        assert p.returncode==0
        return json.loads(p.stdout)
    except Exception as exc:
        return dict(host=host,safe_to_use=False,error_type=type(exc).__name__)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool: rows=list(pool.map(inspect,hosts))
report=dict(action='readiness_inspection',inspection_complete=True,read_only=True,npu_tests_run=False,
    all_64_devices_idle=all(r.get('safe_to_use') is True for r in rows),nodes=rows)
(folder/'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
Path('run/pr1-docker-readiness.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report))
