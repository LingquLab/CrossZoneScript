"""只读查询当前组合的日志阶段和保存证据，不启动或重跑测试。"""
import argparse
import json
from pathlib import Path
import subprocess

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--args-file',type=Path,required=True)
args=parser.parse_args()
options=json.loads(args.args_file.read_text(encoding='utf-8'))
assert set(options)=={'mode','clock','timer'} and options['mode'] in ('smoke','measure')
assert options['clock'] in (0,1) and options['timer'] in (0,1)
context=json.loads(Path('run/pr1-docker-build-context.json').read_text(encoding='utf-8'))
prefix='pr1-'+options['mode']+'-c'+str(options['clock'])+'-t'+str(options['timer'])+'-'
folders=sorted(p for p in Path('run/scripts').glob(prefix+'*') if p.is_dir())
report=dict(action='inspect_saved_run',read_only=True,tests_restarted=False,commit=context['commit'],
    runtimes=[dict(host=p['host'],runtime=p.get('runtime')) for p in context['plans']])
if not folders:
    report['stage']='driver_directory_not_created'
else:
    folder=folders[-1]
    report['run_id']=folder.name
    saved=folder/'result.json'
    if saved.is_file():
        data=json.loads(saved.read_text(encoding='utf-8'))
        report.update(saved_result=True,status=data['status'],test=data.get('test'),postflight=data.get('postflight'))
    else:
        key=next(p for p in (Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa',Path.cwd()/'npass_id_rsa') if p.is_file())
        remote='''import json
from pathlib import Path
base=Path(BASE)
run=RUN
root=base/'results'/run
log=base/'logs'/(run+'.log')
result=dict(stage='running' if log.is_file() else 'waiting_preflight',host_log=str(log),host_output=str(root),errors=[],progress=[])
paths=[log,*root.glob('megamoe_ep64_*/node*.log')]
for path in paths:
    if not path.is_file(): continue
    with path.open('rb') as stream:
        stream.seek(max(0,path.stat().st_size-131072))
        lines=stream.read().decode(errors='replace').splitlines()
    errors=[line[:400] for line in lines if any(word in line for word in ('RuntimeError:','AssertionError:','error:','EE9999','E39999'))]
    if errors: result['errors'].append(dict(file=str(path),lines=errors[:3]))
    progress=[line[:250] for line in lines if any(word in line for word in ('Initializing','timer events','Preparing ','All rank results','H/I='))]
    if progress: result['progress'].append(dict(file=str(path),last=progress[-1]))
result['errors']=result['errors'][:2]
result['progress']=result['progress'][:8]
result['trace_files_collected']=len(list(root.glob('megamoe_ep64_*/node*/case*/rank*_timer.json')))
print(json.dumps(result))
'''.replace('Path(BASE)','Path('+repr(context['plans'][0]['host_base'])+')').replace('run=RUN','run='+repr(folder.name))
        command=['ssh','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=8','-i',str(key),'root@'+context['plans'][0]['host'],'python3 -B -']
        p=subprocess.run(command,input=remote.encode(),capture_output=True,timeout=45)
        assert p.returncode==0,'read_only_inspection_failed'
        report.update(json.loads(p.stdout))
print(json.dumps(report))
