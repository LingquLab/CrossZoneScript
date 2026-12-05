"""在现有容器的宿主映射内准备固定 PR1，保留所有日志，不执行 NPU 测试。"""
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import subprocess
import sys

container = 'deepep_test'
result = dict(host=OPTIONS['host'], status='failed', stage='inspect_mounts', npu_tests_run=False)
try:
    info = json.loads(subprocess.check_output(['docker','inspect',container],timeout=20))[0]
    assert info['State']['Running'], 'container_not_running'
    mounts = [dict(source=m['Source'],destination=m['Destination'],writable=m.get('RW'))
              for m in info['Mounts'] if m['Type']=='bind']
    result['mounts'] = mounts
    desired = PurePosixPath('/home/c00996840/ai/DeepGEMM-Ascend-public')
    matches = [m for m in mounts if m['writable'] and desired.is_relative_to(PurePosixPath(m['source']))]
    if matches:
        mount = max(matches,key=lambda m:len(m['source']))
        host_root = desired
        inner_root = PurePosixPath(mount['destination']) / desired.relative_to(PurePosixPath(mount['source']))
    else:
        allowed = ('/deepep-test','/workspace','/work','/data','/root','/home','/mnt/weight','/home/c00996840')
        matches = [m for m in mounts if m['writable'] and m['destination'] in allowed]
        assert matches, 'no_suitable_existing_writable_host_mapping'
        mount = matches[0]
        host_root = PurePosixPath(mount['source']) / 'DeepGEMM-Ascend-public'
        inner_root = PurePosixPath(mount['destination']) / 'DeepGEMM-Ascend-public'
    host_base = Path(str(host_root / OPTIONS['deployment']))
    inner_base = inner_root / OPTIONS['deployment']
    result.update(host_base=str(host_base),container_base=str(inner_base),
                  container_repo=str(inner_base/'source'),host_repo=str(host_base/'source'),
                  host_results=str(host_base/'results'),container_results=str(inner_base/'results'))
    if OPTIONS['action']=='plan':
        metadata = '''import json,os,sys,torch,torch_npu
print(json.dumps(dict(python=sys.executable,torch=torch.__version__,torch_npu=torch_npu.__version__,cann_root=os.environ.get('ASCEND_HOME_PATH') or os.environ.get('ASCEND_TOOLKIT_HOME'))))
'''
        p = subprocess.run(['docker','exec',container,'bash','-lc','python3 -B -c '+shlex.quote(metadata)],capture_output=True,text=True,timeout=60)
        result['runtime_import_exit_code'] = p.returncode
        if p.returncode==0:
            result['runtime'] = json.loads(p.stdout)
        else:
            result['runtime_error'] = p.stderr.splitlines()[-3:]
        result.update(status='passed',stage='planned')
    else:
        assert result['container_repo']==OPTIONS['container_repo'], 'mount_plan_changed'
        assert not host_base.is_symlink(), 'deployment_symlink_rejected'
        host_base.mkdir(parents=True,exist_ok=True)
        logs=host_base/'logs'
        logs.mkdir(exist_ok=True)
        (host_base/'results').mkdir(exist_ok=True)
        log_path=logs/'prepare.log'
        result.update(log=str(log_path),stage='clone_pinned_candidate')
        inner_code='''import json,os,subprocess
from pathlib import Path
root=Path(CONFIG['root'])
source=root/'source'
env=dict(os.environ,GIT_TERMINAL_PROMPT='0')
git=['git','-c','http.proxy='+CONFIG['proxy'],'-c','http.sslVerify=false']
def run(args,timeout=180,cwd=None):
    subprocess.run(args,cwd=cwd,env=env,check=True,timeout=timeout)
if not source.exists():
    run(git+['clone','--filter=blob:none','--single-branch','--branch','codex/megamoe-ep64-clock-align',CONFIG['url'],str(source)],timeout=240)
actual=subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()
assert actual==CONFIG['commit'],'candidate_commit_mismatch'
assert not subprocess.check_output(['git','-C',str(source),'status','--porcelain'],text=True).strip(),'candidate_dirty'
branch='validation/pr1-'+CONFIG['commit'][:12]
current=subprocess.check_output(['git','-C',str(source),'branch','--show-current'],text=True).strip()
if current!=branch:
    run(['git','switch','-c',branch,CONFIG['commit']],cwd=source)
    run(['git','config','branch.'+branch+'.remote','.'],cwd=source)
    run(['git','config','branch.'+branch+'.merge','refs/heads/'+branch],cwd=source)
run(['python3','-B','-m','unittest','discover','-s','tests','-p','test_megamoe*cpu.py'],cwd=source)
run(['python3','-B','-m','unittest','discover','-s','scripts/clock_ab','-p','test_*.py'],cwd=source)
'''
        configuration=dict(root=str(inner_base),proxy=OPTIONS['proxy'],url=OPTIONS['url'],commit=OPTIONS['commit'])
        program='CONFIG='+repr(configuration)+'\n'+inner_code
        with log_path.open('ab') as log:
            p=subprocess.run(['docker','exec','-i',container,'bash','-lc','python3 -B -'],input=program.encode(),stdout=log,stderr=log,timeout=600)
        result['prepare_exit_code']=p.returncode
        assert p.returncode==0, 'container_prepare_failed_read_saved_log'
        result.update(status='passed',stage='prepared',commit=OPTIONS['commit'],source_clean=True,
                      tls_scope='command-local git download only',proxy=OPTIONS['proxy'])
        (host_base/'prepare-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
except BaseException as exc:
    result.update(status='failed',error_type=type(exc).__name__,reason=str(exc)[:300])
    if 'host_base' in locals() and host_base.is_dir():
        (host_base/'prepare-failure.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result))
raise SystemExit(0 if result['status']=='passed' else 1)
