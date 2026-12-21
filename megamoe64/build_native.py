"""Compile unmodified baseline with a temporary SDK assembled from verified package data."""
import json
import os
from pathlib import Path
import subprocess
import sys

REMOTE = r'''
import datetime,hashlib,json,os,pathlib,re,shutil,signal,subprocess,time
JOB='ma-job-4a055577-8d4d-4c2e-a34c-d063605b2f9b'
REV='99f2e41e0439eecb7b4f7ccb4c7f0d06afbf9b8b'
ATTEMPT=4
assert os.environ.get('MA_JOB_NAME')==JOB and os.environ.get('VC_TASK_INDEX')=='0'
root=pathlib.Path('/tmp/tilexr/hapi-dhp')/JOB
run=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/20261221_174718_'+JOB)
resultdir=run/'nodes/worker-0/results';resultdir.mkdir(parents=True,exist_ok=True)
logdir=root/('build-logs-attempt'+str(ATTEMPT));logdir.mkdir(parents=True,exist_ok=True)
sdk=root/'cann-9.3.0-beta.2-portable'
components=root/'pkg_unpack/cann930-inspection/components'
source=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/repos/DeepGEMM-Ascend-99f2e41')
tilexr=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/installs/tilexr-sdk-2018be38c187')
build=root/'build/pooled_full5'
if (resultdir/'build_result.json').is_file() and not (resultdir/'build_result_attempt1.json').exists():
    shutil.copy2(resultdir/'build_result.json',resultdir/'build_result_attempt1.json')
report={'job':JOB,'revision':REV,'worker':0,'attempt':ATTEMPT,'source':str(source),'sdk':str(sdk),'build_dir':str(build),
        'installer_executed':False,'npu_launched':False,'steps':[]}
def sha(path):
    h=hashlib.sha256()
    with pathlib.Path(path).open('rb') as f:
        for b in iter(lambda:f.read(4*1024*1024),b''):h.update(b)
    return h.hexdigest()
def merge(src,dest):
    for child in src.iterdir():
        out=dest/child.name
        if child.is_symlink():
            target=os.readlink(child)
            if out.is_symlink():assert os.readlink(out)==target, 'Payload link collision'
            else:
                assert not out.exists(), 'Payload file/link collision'
                out.symlink_to(target,target_is_directory=child.is_dir())
        elif child.is_dir():
            assert not out.is_symlink(), 'Payload directory/link collision'
            out.mkdir(exist_ok=True);merge(child,out)
        elif child.is_file():
            assert not out.is_symlink(), 'Payload file/link collision'
            if out.exists():assert not out.is_symlink() and sha(out)==sha(child), 'Different component file collision'
            else:shutil.copy2(child,out)
def command(label,argv,env,timeout,discard_stdout=False):
    log=logdir/(label+'.log')
    with log.open('wb') as out:
        proc=subprocess.Popen(argv,cwd=source,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL if discard_stdout else out,
                              stderr=subprocess.STDOUT,start_new_session=True)
        try:code=proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid,signal.SIGTERM)
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait(timeout=5)
            raise TimeoutError(label+' exceeded its compile-only deadline')
    report['steps'].append({'step':label,'exit':code,'log':str(log)})
    return code,log
try:
    manifest=json.loads((run/'preparation/source_manifest.json').read_text())
    assert manifest['revision']==REV
    assert all(sha(source/f['path'])==f['sha256'] for f in manifest['files']), 'Baseline changed before build'
    if not sdk.exists():
        staging=sdk.with_name(sdk.name+'.staging')
        assert not staging.exists(), 'Partial SDK requires inspection before retry'
        staging.mkdir(parents=True)
        names=['cann-npu-runtime','cann-bisheng-compiler','cann-asc-devkit']
        for name in names:merge(components/name,staging)
        for link,target in [('include','aarch64-linux/include'),('lib64','aarch64-linux/lib64')]:
            path=staging/link
            if not path.exists() and not path.is_symlink():path.symlink_to(target,target_is_directory=True)
        (staging/'bin').mkdir(exist_ok=True)
        for tool in ['bisheng','ld.lld']:
            path=staging/'bin'/tool
            target='../tools/bisheng_compiler/bin/'+tool
            if not path.exists() and not path.is_symlink():path.symlink_to(target)
        assert (staging/'aarch64-linux/asc/include/adv_api').is_dir()
        assert (staging/'include/acl/acl.h').is_file()
        assert (staging/'lib64/libascendcl.so').is_file()
        (staging/'portable-sdk.json').write_text(json.dumps({'version':'9.3.0-beta.2','components':names,'installer_executed':False})+'\n')
        staging.rename(sdk)
    assert json.loads((sdk/'portable-sdk.json').read_text())['version']=='9.3.0-beta.2'
    env=dict(os.environ)
    for variable in ['PATH','LD_LIBRARY_PATH','LIBRARY_PATH','CPATH','CPLUS_INCLUDE_PATH','C_INCLUDE_PATH']:
        env[variable]=':'.join(p for p in env.get(variable,'').split(':') if p and '/usr/local/Ascend/cann' not in p and '/usr/local/Ascend/ascend-toolkit' not in p)
    libs=[str(sdk/'lib64'),str(sdk/'tools/bisheng_compiler/lib'),str(sdk/'tools/bisheng_compiler/lib64'),str(tilexr/'lib64'),'/usr/local/Ascend/driver/lib64/common','/usr/local/Ascend/driver/lib64/driver']
    env.update(ASCEND_HOME_PATH=str(sdk),ASCEND_OPP_PATH=str(sdk/'opp'),TILEXR_PREFIX=str(tilexr),CXX='/usr/bin/g++',
               PATH=str(sdk/'bin')+':'+env['PATH'],LD_LIBRARY_PATH=':'.join(libs+[env.get('LD_LIBRARY_PATH','')]),
               PYTHONPYCACHEPREFIX=str(root/'pycache'),ASCEND_CACHE_PATH=str(root/'jit_cache'),
               COMBINE_WQE_BATCH='32',COMBINE_R3='1',COMBINE_M2='0',TILEXR_TEST_RUN_ID='full5-build-4a055577-worker0')
    env.pop('COMBINE_SLICE_CHANNELS',None)
    include_roots=[sdk/'aarch64-linux/asc/include',sdk/'aarch64-linux/include/ascendc',sdk/'aarch64-linux/ascendc/include']
    matching=[p for p in include_roots if (p/'c_api/asc_simd.h').is_file()]
    if not matching:
        found=[p for p in (sdk/'aarch64-linux').rglob('asc_simd.h') if p.parent.name=='c_api' and p.is_file()]
        assert found and len({sha(p) for p in found})==1, 'Cannot identify an unambiguous 9.3 asc_simd header'
        matching=[found[0].parent.parent]
    implementation_root=matching[0].parent
    assert (implementation_root/'impl/utils/common_types.h').is_file(), '9.3 devkit implementation header is absent from the expected asc root'
    interface=matching[0]/'interface'
    assert (interface/'kernel_tpipe.h').is_file(), 'Ascend public-interface kernel_tpipe header is missing'
    headers=[str(matching[0]),str(implementation_root),str(interface),str(sdk/'include')]
    env['CPATH']=':'.join(headers+([env['CPATH']] if env.get('CPATH') else []))
    env['CPLUS_INCLUDE_PATH']=':'.join(headers+([env['CPLUS_INCLUDE_PATH']] if env.get('CPLUS_INCLUDE_PATH') else []))
    report['header_search_paths']=headers
    selected_env={k:env[k] for k in ['ASCEND_HOME_PATH','ASCEND_OPP_PATH','TILEXR_PREFIX','CXX','LD_LIBRARY_PATH','PATH','CPATH','CPLUS_INCLUDE_PATH','PYTHONPYCACHEPREFIX','ASCEND_CACHE_PATH','COMBINE_WQE_BATCH','COMBINE_R3','COMBINE_M2']}
    (root/'build-env.json').write_text(json.dumps(selected_env,indent=2)+'\n')
    (root/('build-env-attempt'+str(ATTEMPT)+'.json')).write_text(json.dumps(selected_env,indent=2)+'\n')
    for label,argv in [('bisheng_version',[str(sdk/'bin/bisheng'),'--version']),('linker_version',[str(sdk/'bin/ld.lld'),'--version']),('runtime_ldd',['ldd',str(sdk/'lib64/libascendcl.so')])]:
        code,log=command(label,argv,env,20)
        assert code==0, label+' failed'
        text=log.read_text(errors='replace')
        if label=='runtime_ldd':
            report['runtime_missing']=[s.strip()[:180] for s in text.splitlines() if 'not found' in s]
            assert not report['runtime_missing'], 'Portable runtime dependency missing'
            assert '/cann-9.2.2/' not in text, 'Old CANN runtime dependency unexpectedly resolved'
        elif label=='bisheng_version':report['compiler_version']=text.splitlines()[0][:180] if text else ''
    preprocess_flags=[str(sdk/'bin/bisheng'),'-O2','--npu-arch=dav-3510','--cce-aicore-only',
                      '-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false',
                      '-Wno-deprecated-declarations','-std=c++20','-Ideep_gemm/include',
                      '-I'+str(tilexr/'include'),'-I'+str(sdk/'aarch64-linux/asc/include/adv_api'),
                      '-DDEEP_GEMM_COMBINE_WQE_BATCH=32','-DDEEP_GEMM_COMBINE_R3=1','-DDEEP_GEMM_COMBINE_M2=0','-E']
    preprocess_env=dict(env,CCC_OVERRIDE_OPTIONS='+-U__cpp_concepts')
    for label,filename in [('preprocess_full5','full5_stage4_npu.asc'),('preprocess_profiled','full5_profiled_npu.asc'),('preprocess_clock','combine_clock.asc')]:
        code,log=command(label,preprocess_flags+['tests/megamoe_pooled/'+filename],preprocess_env,90,discard_stdout=True)
        assert code==0, label+' failed; full native build was not started'
    report['all_three_preprocess_passed']=True
    code,log=command('native_build',['bash','tests/megamoe_pooled/run_full5_distributed.sh','build',str(build)],env,900)
    assert code==0, 'Baseline native build failed'
    names=['full5_distributed.o','full5_distributed_profiled.o','full5_distributed_host']
    report['artifacts']=[{'name':name,'bytes':(build/name).stat().st_size,'sha256':sha(build/name)} for name in names]
    assert all(sha(source/f['path'])==f['sha256'] for f in manifest['files']), 'Baseline changed during build'
    report['baseline_unchanged']=True
    report['status']='COMPILE_PASS'
except Exception as exc:
    report.update(status='COMPILE_FAILED',error_type=type(exc).__name__,error=str(exc)[:350])
    report['compiler_errors']=[]
    for step in report['steps']:
        if step.get('exit')!=0:
            text=pathlib.Path(step['log']).read_text(errors='replace')
            report['compiler_errors']=[s[:250] for s in text.splitlines() if re.search(r'(?i)(fatal error:|error:|undefined reference|not found|unsupported|unrecognized)',s)][:4]
finally:
    (resultdir/'build_result.json').write_text(json.dumps(report,indent=2)+'\n')
    (resultdir/('build_result_attempt'+str(ATTEMPT)+'.json')).write_text(json.dumps(report,indent=2)+'\n')
    sharedlogs=run/'nodes/worker-0/logs';sharedlogs.mkdir(parents=True,exist_ok=True)
    for log in logdir.glob('*.log'):shutil.copy2(log,sharedlogs/('attempt'+str(ATTEMPT)+'-'+log.name))
print(json.dumps(report,separators=(',',':')))
raise SystemExit(0 if report.get('status')=='COMPILE_PASS' else 1)
'''


def main():
    ssh=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    argv=[str(ssh),'-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=10',
          '-o','StrictHostKeyChecking=accept-new','-i','C:/Users/d00943142/.ssh/public_huabei3_fp8.pem',
          '-p','31139','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
    p=subprocess.run(argv,input=REMOTE,capture_output=True,text=True,timeout=1350)
    folder=Path.cwd()/'native-build-worker0';folder.mkdir(exist_ok=True)
    (folder/'stdout.log').write_text(p.stdout,encoding='utf-8');(folder/'stderr.log').write_text(p.stderr,encoding='utf-8')
    print(json.dumps({'ssh_exit':p.returncode,'error':p.stderr[:300]}))
    for line in p.stdout.splitlines():
        if line.startswith('{'):
            print(line)
            if p.returncode:
                try:
                    report=json.loads(line)
                    brief={k:report[k] for k in ['status','attempt','error','compiler_errors'] if k in report}
                    print(json.dumps(brief,separators=(',',':')),file=sys.stderr)
                except ValueError:pass
    return p.returncode


if __name__=='__main__':raise SystemExit(main())
