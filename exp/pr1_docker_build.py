"""更新固定候选并在 node 0 容器构建，同步原生快照及验证八机导入，不运行 NPU 用例。"""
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
previous=json.loads(Path('run/pr1-docker-prepared-context.json').read_text(encoding='utf-8'))
assert previous['status']=='passed' and len(previous['plans'])==8
plans=previous['plans']
hosts=[p['host'] for p in plans]
key=next(p for p in (Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa',Path.cwd()/'npass_id_rsa') if p.is_file())
stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
folder=Path('run/scripts')/('pr1-build-'+options['commit'][:12]+'-'+stamp)
folder.mkdir(parents=True)
remote='''import json,shlex,subprocess
from pathlib import Path
result=dict(host=CONFIG['host'],action=CONFIG['action'],commit=CONFIG['commit'],status='failed',npu_tests_run=False,
    host_base=CONFIG['host_base'],container_base=CONFIG['container_base'],container_repo=CONFIG['container_repo'])
base=Path(CONFIG['host_base'])
log_path=base/'logs'/(CONFIG['action']+'-'+CONFIG['commit'][:12]+'-'+CONFIG['stamp']+'.log')
result['log']=str(log_path)
try:
    assert base.is_dir() and not base.is_symlink(),'prepared_host_mapping_missing'
    program='CONFIG='+repr(CONFIG)+'\\n'+INNER
    with log_path.open('xb') as log:
        p=subprocess.run(['docker','exec','-i','deepep_test','timeout','-k','20s',
            '1200s' if CONFIG['action']=='build' else '240s','bash','-lc','python3 -u -B -'],
            input=program.encode(),stdout=log,stderr=log,timeout=1230 if CONFIG['action']=='build' else 270)
    result['exit_code']=p.returncode
    assert p.returncode==0,'container_phase_failed_read_saved_log'
    markers=[line[len('PR1_BUILD_RESULT '):] for line in log_path.read_text(errors='replace').splitlines() if line.startswith('PR1_BUILD_RESULT ')]
    assert markers,'missing_phase_result'
    result.update(json.loads(markers[-1]),status='passed')
except Exception as exc:
    result.update(error_type=type(exc).__name__,reason=str(exc)[:250])
(base/('receipt-'+CONFIG['action']+'-'+CONFIG['stamp']+'.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result))
'''
refresh='''import json,os,subprocess
from pathlib import Path
source=Path(CONFIG['container_repo'])
def git(*args,capture=False):
    command=['git','-c','http.proxy='+CONFIG['proxy'],'-c','http.sslVerify=false',*args]
    if capture: return subprocess.check_output(command,cwd=source,text=True,timeout=180).strip()
    subprocess.run(command,cwd=source,check=True,timeout=180,env=dict(os.environ,GIT_TERMINAL_PROMPT='0'))
actual=git('rev-parse','HEAD',capture=True)
assert actual in (CONFIG['previous_commit'],CONFIG['commit']),'unexpected_candidate_state'
assert not git('status','--porcelain',capture=True),'candidate_dirty'
if actual!=CONFIG['commit']:
    git('fetch','origin',CONFIG['commit'])
    assert git('rev-parse','FETCH_HEAD',capture=True)==CONFIG['commit']
    branch='validation/pr1-'+CONFIG['commit'][:12]
    git('switch','-c',branch,CONFIG['commit'])
    git('config','branch.'+branch+'.remote','.')
    git('config','branch.'+branch+'.merge','refs/heads/'+branch)
for directory,pattern in (('tests','test_megamoe*cpu.py'),('scripts/clock_ab','test_*.py')):
    subprocess.run(['python3','-B','-m','unittest','discover','-s',directory,'-p',pattern],cwd=source,check=True,timeout=45)
assert git('rev-parse','HEAD',capture=True)==CONFIG['commit']
print('PR1_BUILD_RESULT '+json.dumps(dict(source_clean=True,cpu_checks_passed=True)),flush=True)
'''
build='''import json,os,sys
from pathlib import Path
from types import SimpleNamespace
source=Path(CONFIG['container_repo'])
os.environ['MEGAMOE_GIT_PROXY']=CONFIG['proxy']
os.environ['GIT_SSL_NO_VERIFY']='1'
os.environ['GIT_TERMINAL_PROMPT']='0'
sys.path.insert(0,str(source/'scripts'))
import run_megamoe_ep64 as runner
output=Path(CONFIG['container_base'])/'results'/('build-'+CONFIG['commit'][:12]+'-'+CONFIG['stamp'])
output.mkdir()
args=SimpleNamespace(hosts=CONFIG['hosts'],repo=str(source),python='python3',env_file=None,worker_container='deepep_test')
snapshot=runner.prepare_code(args,output)
sync=json.loads((output/'code_sync.json').read_text())
assert sync['commit']==CONFIG['commit'],'built_candidate_mismatch'
print('PR1_BUILD_RESULT '+json.dumps(dict(snapshot=str(snapshot),build_output=str(output),
    native_package_built=True,all_eight_imports_verified=True,device_jit_validated=False)),flush=True)
'''
def phase(plan,action):
    config=dict(options,previous_commit=previous['commit'],stamp=stamp,action=action,hosts=hosts,
        **{k:plan[k] for k in ('host','host_base','container_base','container_repo')})
    source='CONFIG='+repr(config)+'\nINNER='+repr(build if action=='build' else refresh)+'\n'+remote
    command=['ssh','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=8','-i',str(key),'root@'+plan['host'],'python3 -B -']
    try:
        p=subprocess.run(command,input=source.encode(),capture_output=True,timeout=1260 if action=='build' else 300)
        (folder/(plan['host']+'-'+action+'.log')).write_bytes(p.stdout+p.stderr)
        result=json.loads(p.stdout)
        result['ssh_exit_code']=p.returncode
        return result
    except Exception as exc:
        return dict(host=plan['host'],action=action,status='failed',error_type=type(exc).__name__)
report=dict(status='failed',commit=options['commit'],npu_tests_run=False,plans=plans)
first=phase(plans[0],'refresh')
report['nodes']=[first]
if first['status']=='passed':
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        future=pool.submit(phase,plans[0],'build')
        refreshed=list(pool.map(lambda p:phase(p,'refresh'),plans[1:]))
        report['nodes']+=refreshed
        report['build']=future.result()
    if all(r['status']=='passed' for r in report['nodes']) and report['build']['status']=='passed':
        report['status']='passed'
(folder/'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
Path('run/pr1-docker-build-context.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report))
raise SystemExit(0 if report['status']=='passed' else 1)
