"""Rebuild only the exact published fix; never install or execute NPU kernels."""
import json
import pathlib
import shlex
import common
SHA='31a9644a669858c2dfbe83d9b72964fb732f76d6'
BASE=common.BASE+'/latest-a83011cb7e8a'
common.LOGS=pathlib.Path.cwd()/'compile-31a9644-logs'
from common import emit,run,scp,ssh
REMOTE=r'''
import hashlib,json,os,pathlib,subprocess
BASE=pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/latest-a83011cb7e8a')
SHA='31a9644a669858c2dfbe83d9b72964fb732f76d6'
REPO=BASE/'DeepEP'
WHEELS=BASE/'wheels-31a9644a6698'
assert not WHEELS.exists(),'compile attempt already exists; inspect before repeating'
subprocess.run(['git','diff','--quiet','HEAD'],cwd=REPO,check=True,timeout=20)
for label,command in [('fetch',['git','fetch','--no-recurse-submodules',str(BASE/'source-31a9644.bundle'),SHA]),('checkout',['git','checkout','--detach',SHA])]:
    with (BASE/('compile31-'+label+'.stdout')).open('wb') as out,(BASE/('compile31-'+label+'.stderr')).open('wb') as err:
        subprocess.run(command,cwd=REPO,stdout=out,stderr=err,check=True,timeout=90)
os.environ.update(DEEPEP_NPU_ARCH='Ascend950',CMAKE_BUILD_PARALLEL_LEVEL='4',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',DEEPEP_LL_REFERENCE_PROFILE='OFF',PYTHONDONTWRITEBYTECODE='1')
python=BASE/'.venv/bin/python'
os.environ['PATH']=str(python.parent)+os.pathsep+os.environ.get('PATH','')
for name in ('SHMEM_ROOT','CATLASS_ROOT'):os.environ.pop(name,None)
WHEELS.mkdir()
command=[str(python),'-m','pip','wheel','--no-index','--no-build-isolation','--no-deps','-v','.', '-w',str(WHEELS)]
report={'revision':SHA,'build_command':command,'reference_profile':False,'installed':False,'npu_test_started':False}
with (BASE/'compile31-wheel.stdout').open('wb') as out,(BASE/'compile31-wheel.stderr').open('wb') as err:
    try:
        process=subprocess.run(command,cwd=REPO,stdout=out,stderr=err,timeout=1400)
        report['build_exit_code']=process.returncode
    except subprocess.TimeoutExpired:
        report['build_exit_code']=None;report['timed_out']=True
candidates=list(WHEELS.glob('*.whl'))
report['build_succeeded']=report['build_exit_code']==0 and len(candidates)==1
if report['build_succeeded']:
    wheel=candidates[0];report.update(wheel=str(wheel),wheel_sha256=hashlib.sha256(wheel.read_bytes()).hexdigest())
else:
    import re
    lines=(BASE/'compile31-wheel.stderr').read_text(errors='replace').splitlines()
    errors=[]
    for i,line in enumerate(lines):
        if re.search(r'\b(?:fatal )?error:|\b\w*(?:Error|Exception)\b|FAILED:',line):
            errors.append({'log_line':i+1,'error':line.strip()[:1200],'context':lines[max(0,i-2):i+2]})
            if len(errors)==8:break
    report['first_errors']=errors
(BASE/'compile31-result.json').write_text(json.dumps(report))
print(json.dumps(report),flush=True)
'''
def main():
    artifacts=pathlib.Path(r'D:\7_server_check\crose-zone\DeepEP-compile-31a9644')
    artifacts.mkdir(exist_ok=True,parents=True)
    repo=pathlib.Path(r'D:\7_server_check\crose-zone\DeepEP-latest-a83011c')
    run(['git','-C',str(repo),'fetch','--no-recurse-submodules','origin',SHA],'green-fetch',150)
    run(['git','-C',str(repo),'update-ref','refs/heads/compile-31a9644',SHA],'green-pin',15)
    bundle=artifacts/'source-31a9644.bundle'
    assert not bundle.exists(),'saved attempt exists; inspect before repeating'
    run(['git','-C',str(repo),'bundle','create',str(bundle),'refs/heads/compile-31a9644','^3ab09f5ee8fe0a6f189163e7ff580466e18677bf'],'green-bundle',60)
    script=artifacts/'compile31_remote.py';script.write_text(REMOTE,encoding='utf-8')
    scp('90.90.93.83',bundle,BASE+'/source-31a9644.bundle','upload-source',120)
    scp('90.90.93.83',script,BASE+'/ops/compile31_remote.py','upload-script')
    command='source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; exec /root/miniconda3/envs/py311_zyq/bin/python '+shlex.quote(BASE+'/ops/compile31_remote.py')
    report=json.loads(ssh('90.90.93.83','timeout 1500s bash -c '+shlex.quote(command),'compile',1530).strip())
    assert report['revision']==SHA and report['installed'] is False and report['npu_test_started'] is False
    emit({'host':'90.90.93.83','measurement':'compiler_outcome_only',**report})
if __name__=='__main__':main()
