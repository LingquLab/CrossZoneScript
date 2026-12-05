"""只读核对 smoke 后的占用 PID、启动时间及候选目录归属，不终止进程。"""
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
context=json.loads(Path('run/pr1-docker-build-context.json').read_text(encoding='utf-8'))
smoke=json.loads(Path('run/pr1-smoke-c1-t1-result.json').read_text(encoding='utf-8'))
assert smoke['test']['test_exit_code']==0 and smoke['commit']==context['commit']
source=Path(__file__).with_name('inspect_occupants_node.py').read_text(encoding='utf-8')
key=next(p for p in (Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa',Path.cwd()/'npass_id_rsa') if p.is_file())
folder=Path('run/scripts')/('pr1-occupants-'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
folder.mkdir(parents=True)
def inspect(plan):
    owned=[context['build']['snapshot'],plan['container_repo'],str(Path(plan['host_base'])/'source')]
    remote='''import concurrent.futures,datetime,json
from pathlib import Path
scope={'__name__':'pr1_occupants','OWNED_PATHS':OWNED}
exec(compile(SOURCE,'approved_occupant_inspector','exec'),scope)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    devices=list(pool.map(scope['inspect'],range(8)))
for device in devices:
    for process in device['processes']: process.pop('references_arcvexa_checkout',None)
report=dict(host=HOST,read_only=True,inspection_complete=all(d['state'] in ('idle','busy') for d in devices),
    devices=devices,tests_restarted=False,processes_terminated=False)
path=Path(BASE)/'logs'/('occupants-'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S')+'.json')
path.write_text(json.dumps(report,indent=2),encoding='utf-8')
report['evidence']=str(path)
print(json.dumps(report))
'''
    code='HOST='+repr(plan['host'])+'\nBASE='+repr(plan['host_base'])+'\nOWNED='+repr(owned)+'\nSOURCE='+repr(source)+'\n'+remote
    command=['ssh','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=8','-i',str(key),'root@'+plan['host'],'python3 -B -']
    try:
        p=subprocess.run(command,input=code.encode(),capture_output=True,timeout=60)
        (folder/(plan['host']+'.log')).write_bytes(p.stdout+p.stderr)
        assert p.returncode==0
        return json.loads(p.stdout)
    except Exception as exc:
        return dict(host=plan['host'],inspection_complete=False,error_type=type(exc).__name__)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool: rows=list(pool.map(inspect,context['plans']))
report=dict(action='inspect_postflight_occupant_identity',read_only=True,tests_restarted=False,
    processes_terminated=False,commit=context['commit'],original_smoke_status=smoke['status'],nodes=rows)
(folder/'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report))
raise SystemExit(0 if all(r['inspection_complete'] for r in rows) else 1)
