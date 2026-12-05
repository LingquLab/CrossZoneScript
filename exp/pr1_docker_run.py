"""每次仅运行一个 clock/timer 组合；执行前后检查64卡，不重放已有任务。"""
import argparse
import concurrent.futures
import datetime
import json
from pathlib import Path
import subprocess

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--args-file',type=Path,required=True)
args=parser.parse_args()
options=json.loads(args.args_file.read_text(encoding='utf-8'))
assert set(options)=={'commit','proxy','mode','clock','timer'}
assert options['mode'] in ('smoke','measure') and options['clock'] in (0,1) and options['timer'] in (0,1)
assert options['proxy']=='http://141.1.209.5:9999'
context=json.loads(Path('run/pr1-docker-build-context.json').read_text(encoding='utf-8'))
assert context['status']=='passed' and context['commit']==options['commit'] and context['build']['all_eight_imports_verified']
plans=context['plans']
key=next(p for p in (Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa',Path.cwd()/'npass_id_rsa') if p.is_file())
stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
index=4 if options['mode']=='smoke' else options['clock']*2+options['timer']
run_id='pr1-'+options['mode']+'-c'+str(options['clock'])+'-t'+str(options['timer'])+'-'+stamp
socket_start=34000+index*200
folder=Path('run/scripts')/run_id
folder.mkdir(parents=True)
source=Path(__file__).with_name('pr1_docker_run_remote.py').read_text(encoding='utf-8')
checker=(Path(__file__).resolve().parents[1]/'arcvexa/diagnostics/check_npu_status.py').read_text(encoding='utf-8')
def phase(plan,action):
    config=dict(options,run_id=run_id,action=action,port=29870+index,
        socket_range=str(socket_start)+'-'+str(socket_start+127),
        **{k:plan[k] for k in ('host','host_base','container_base','container_repo')})
    code='CONFIG='+repr(config)+'\nCHECKER='+repr(checker)+'\n'+source
    command=['ssh','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=8','-i',str(key),'root@'+plan['host'],'python3 -B -']
    try:
        p=subprocess.run(command,input=code.encode(),capture_output=True,timeout=1980 if action=='run' else 190)
        (folder/(plan['host']+'-'+action+'.log')).write_bytes(p.stdout+p.stderr)
        result=json.loads(p.stdout)
        result['ssh_exit_code']=p.returncode
        return result
    except Exception as exc:
        return dict(host=plan['host'],action=action,status='failed',error_type=type(exc).__name__,remote_completion_unconfirmed=action=='run')
report=dict(options,status='failed',run_id=run_id,npu_tests_run=False)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    report['preflight']=list(pool.map(lambda p:phase(p,'gate'),plans))
if all(r['status']=='passed' for r in report['preflight']):
    result=phase(plans[0],'run')
    report.update(test=result,npu_tests_run=result.get('npu_tests_run',False))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        report['postflight']=list(pool.map(lambda p:phase(p,'postflight'),plans))
    if result['status']=='passed' and all(r['status']=='passed' for r in report['postflight']): report['status']='passed'
else:
    report['reason']='not_all_64_devices_confirmed_idle'
(folder/'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
Path('run/pr1-'+options['mode']+'-c'+str(options['clock'])+'-t'+str(options['timer'])+'-result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report))
raise SystemExit(0 if report['status']=='passed' else 1)
