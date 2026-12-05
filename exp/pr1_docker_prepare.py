"""绿区八机容器 PR1 准备驱动，先核对统一宿主映射，再克隆固定提交。"""
import argparse
import concurrent.futures
import datetime
import json
from pathlib import Path
import re
import subprocess

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--args-file',type=Path,required=True)
args=parser.parse_args()
options=json.loads(args.args_file.read_text(encoding='utf-8'))
assert set(options)=={'commit','proxy'} and re.fullmatch('[0-9a-f]{40}',options['commit'])
assert options['proxy']=='http://141.1.209.5:9999'
hosts=['141.61.54.180','141.61.54.176','141.61.54.172','141.61.54.168','141.61.54.220','141.61.54.216','141.61.54.212','141.61.54.208']
key=next(p for p in (Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa',Path.cwd()/'npass_id_rsa') if p.is_file())
stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
deployment='pr1-'+options['commit'][:12]+'-'+stamp
output=Path.cwd()/'run/scripts'/deployment
output.mkdir(parents=True)
source=Path(__file__).with_name('pr1_docker_prepare_remote.py').read_text(encoding='utf-8')
def node(host,action,plan=None):
    payload=dict(options,host=host,action=action,deployment=deployment,url='https://github.com/chaowick/DeepGEMM-Ascend-public.git')
    if plan: payload['container_repo']=plan['container_repo']
    code=('OPTIONS='+repr(payload)+'\n'+source).encode()
    command=['ssh','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=8','-i',str(key),'root@'+host,'python3 -B -']
    try:
        p=subprocess.run(command,input=code,capture_output=True,timeout=660 if action=='prepare' else 100)
        (output/(host+'-'+action+'.log')).write_bytes(p.stdout+p.stderr)
        row=json.loads(p.stdout)
        row['ssh_exit_code']=p.returncode
        return row
    except Exception as exc:
        return dict(host=host,status='failed',stage=action,error_type=type(exc).__name__)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    plans=list(pool.map(lambda h:node(h,'plan'),hosts))
report=dict(status='failed',commit=options['commit'],deployment=deployment,plans=plans,npu_tests_run=False)
try:
    assert all(p['status']=='passed' for p in plans),'one_or_more_mount_plans_failed'
    assert len({p['container_repo'] for p in plans})==1,'container_paths_differ_across_nodes'
    first=node(plans[0]['host'],'prepare',plans[0])
    report['nodes']=[first]
    assert first['status']=='passed','master_prepare_failed'
    with concurrent.futures.ThreadPoolExecutor(max_workers=7) as pool:
        results=[first,*pool.map(lambda p:node(p['host'],'prepare',p),plans[1:])]
    report['nodes']=results
    assert all(r['status']=='passed' for r in results),'one_or_more_prepares_failed'
    report['status']='passed'
except AssertionError as exc:
    report['reason']=str(exc)
(output/'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
Path('run/pr1-docker-prepared-context.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report))
raise SystemExit(0 if report['status']=='passed' else 1)
