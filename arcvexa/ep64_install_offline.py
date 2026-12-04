"""将已校验的离线环境安装到八机独立 arc-vexa 目录，并探测编译能力；不运行 NPU。"""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

from ep64_preflight import HOSTS


REMOTE = r'''
import datetime,hashlib,json,os,shutil,subprocess,tarfile
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
prefix=Path('/home/anaconda3/envs/arc-vexa')
assert os.geteuid()==0 and (root/'REVISION').read_text().strip()=='323e1f5942b7cfb3eb856fc8c3a21f3881f2c151'
assert not prefix.exists(), 'existing_destination_requires_inspection'
archive=root/'.arcvexa/packages/ep64-offline/arc-vexa-py312-aarch64-verified.tar.gz'
with archive.open('rb') as stream: assert hashlib.file_digest(stream,'sha256').hexdigest()==EXPECTED_HASH
stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
log_path=root/'run/scripts'/('ep64-offline-install_'+stamp+'.log')
result=dict(status='failed',environment_ready=False,npu_tests_run=False,archive_sha256=EXPECTED_HASH)
stage='unpack_environment'
with log_path.open('xb') as log:
    try:
        prefix.mkdir()
        with tarfile.open(archive) as package:
            for member in package:
                p=Path(member.name)
                assert not p.is_absolute() and '..' not in p.parts
            package.extractall(prefix,filter='data')
        python=prefix/'bin/python'
        env=dict(os.environ,PATH=str(prefix/'bin')+os.pathsep+os.environ.get('PATH',''),
                 LD_LIBRARY_PATH=str(prefix/'lib')+':'+os.environ.get('LD_LIBRARY_PATH',''))
        env.pop('PYTHONPATH',None)
        stage='verify_python_and_dependencies'
        probe='import importlib.metadata as m,json,sys; assert sys.version_info[:2]==(3,12); v={n:m.version(n) for n in ("torch","torch-npu","numpy")}; assert v=={"torch":"2.13.0+cpu","torch-npu":"2.13.0rc1","numpy":"1.26.4"}; print(json.dumps(v))'
        checked=subprocess.run([str(python),'-I','-c',probe],env=env,stdout=subprocess.PIPE,stderr=log,timeout=30)
        assert checked.returncode==0, 'relocated_python_or_versions_failed'
        result['versions']=json.loads(checked.stdout)
        checked=subprocess.run([str(python),'-I','-m','pip','check'],env=env,stdout=log,stderr=log,timeout=60)
        assert checked.returncode==0, 'relocated_pip_check_failed'
        state=dict(name='arc-vexa',conda='/home/anaconda3/bin/conda',prefix=str(prefix),offline_source_sha256=EXPECTED_HASH)
        (root/'.arcvexa/conda.json').write_text(json.dumps(state,indent=2))
        result.update(environment_ready=True,environment=state,pip_check_passed=True)
        stage='probe_cxx20_format'
        build=root/'.arcvexa/build/ep64'
        build.mkdir(parents=True,exist_ok=True)
        compiler=shutil.which('g++',path=env['PATH'])
        result['compiler']=compiler
        result['cxx20_format_passed']=False
        if compiler:
            version=subprocess.run([compiler,'--version'],env=env,stdout=subprocess.PIPE,stderr=log,timeout=10)
            result['compiler_version']=version.stdout.decode(errors='replace').splitlines()[0]
            compiled=subprocess.run([compiler,'-std=c++20','-x','c++','-','-o',str(build/'format')],env=env,
                input=b'#include <format>\nint main(){return std::format("{}",7)!="7";}\n',stdout=log,stderr=log,timeout=60)
            if compiled.returncode==0:
                verified=subprocess.run([str(build/'format')],env=env,stdout=log,stderr=log,timeout=10)
                result['cxx20_format_passed']=verified.returncode==0
        cann=Path('/usr/local/Ascend/cann-9.2.0')
        result['cann_dependencies']={name:(cann/'lib64'/name).is_file() for name in ('libhcomm.so','libascendcl.so','libtopoaddrinfo.so')}
        result['build_tools']={name:shutil.which(name,path=env['PATH']) for name in ('cmake','ninja','g++')}
        result.update(status='passed',backend_built=False)
    except Exception as error:
        result.update(failed_stage=stage,error_type=type(error).__name__,reason=str(error) if isinstance(error,AssertionError) else 'see_saved_log')
shutil.copyfile(log_path,root/'run/scripts/ep64-offline-install_final.log')
result['log']=str(log_path)
(root/'run/scripts/ep64-offline-install-result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
raise SystemExit(0 if result['status']=='passed' else 1)
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；支持 hosts/max_workers；默认八机、并发 1')
    parser.add_argument('--hosts',nargs='+',choices=HOSTS,default=HOSTS,help='目标节点；默认已授权八机')
    parser.add_argument('--max-workers',type=int,default=1,help='SSH 传输并发，默认 1，最大 2')
    args=parser.parse_args()
    if args.args_file:
        config=json.loads(args.args_file.read_text(encoding='utf-8'))
        assert isinstance(config,dict) and not set(config)-{'hosts','max_workers'}
        args.hosts=config.get('hosts',args.hosts)
        args.max_workers=config.get('max_workers',args.max_workers)
    assert isinstance(args.hosts,list) and args.hosts and len(set(args.hosts))==len(args.hosts) and set(args.hosts)<=set(HOSTS)
    assert type(args.max_workers) is int and 1<=args.max_workers<=2
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    package=json.loads((base/'ep64-offline-environment.json').read_text(encoding='utf-8'))
    assert package['pc_copy_verified'] and package['pip_check_passed']
    archive=Path(package['pc_archive'])
    digest=hashlib.sha256()
    with archive.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''): digest.update(chunk)
    assert digest.hexdigest()==package['sha256'] and archive.stat().st_size==package['size']
    key=next(p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',base/'npass_id_rsa',
                        Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa') if p.is_file())
    options=['-i',str(key),'-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=15','-o','StrictHostKeyChecking=accept-new']
    ssh=context['ssh']
    env=dict(os.environ)
    env['PATH']=str(Path(ssh).parent)+os.pathsep+env.get('PATH','')
    target='/home/c00996840/ai/ArcVexa/.arcvexa/packages/ep64-offline'
    code=('EXPECTED_HASH='+repr(package['sha256'])+'\n'+REMOTE).encode()
    basename='arc-vexa-py312-aarch64-verified.tar.gz'
    inspect_code='import json; from pathlib import Path; p=Path('+repr(target+'/'+basename)+'); print(json.dumps(dict(exists=p.exists(),size=p.stat().st_size if p.is_file() else 0)))'
    stream_code='''import hashlib,json,signal,sys
from pathlib import Path
signal.alarm(570)
target=Path(TARGET)
target.parent.mkdir(parents=True,exist_ok=True)
assert not target.exists()
incoming=target.with_suffix('.incoming')
digest=hashlib.sha256()
size=0
with incoming.open('xb') as output:
    while True:
        chunk=sys.stdin.buffer.read(1024*1024)
        if not chunk: break
        output.write(chunk)
        digest.update(chunk)
        size+=len(chunk)
assert size==SIZE and digest.hexdigest()==DIGEST, 'ssh_stream_integrity_failed'
incoming.rename(target)
print(json.dumps(dict(size=size,sha256=digest.hexdigest())))
'''
    stream_code='TARGET='+repr(target+'/'+basename)+'\nSIZE='+repr(package['size'])+'\nDIGEST='+repr(package['sha256'])+'\n'+stream_code
    def install(host):
        with (base/('ep64-offline-install-'+host+'.log')).open('wb') as log:
            try:
                inspected=subprocess.run([ssh,'-T',*options,'root@'+host,'python3 -B -c '+shlex.quote(inspect_code)],
                    env=env,stdout=subprocess.PIPE,stderr=log,timeout=30,check=True)
                state=json.loads(inspected.stdout)
                if state['exists']:
                    assert state['size']==package['size'], 'existing_verified_archive_size_mismatch'
                else:
                    with archive.open('rb') as incoming:
                        transferred=subprocess.run([ssh,'-T',*options,'root@'+host,'python3 -B -c '+shlex.quote(stream_code)],
                            env=env,stdin=incoming,stdout=subprocess.PIPE,stderr=log,timeout=600,check=True)
                    assert json.loads(transferred.stdout)['sha256']==package['sha256']
                p=subprocess.run([ssh,*options,'root@'+host,'python3 -B -'],env=env,input=code,stdout=subprocess.PIPE,stderr=log,timeout=420)
                log.write(p.stdout)
                return dict(host=host,ssh_exit_code=p.returncode,**json.loads(p.stdout))
            except (subprocess.TimeoutExpired,subprocess.CalledProcessError,ValueError,AssertionError) as error:
                log.flush()
                lines=(base/('ep64-offline-install-'+host+'.log')).read_text(encoding='utf-8',errors='replace').splitlines()
                safe=[re.sub(r'[\x00-\x08\x0b-\x1f]','',line) for line in lines if not re.search(r'password|secret|authorization|PRIVATE KEY',line,re.I)]
                return dict(host=host,status='failed',failed_stage='install_transport',error_type=type(error).__name__,
                            error_excerpt='\n'.join(safe[-8:])[-800:])
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.max_workers) as pool:
        hosts=list(pool.map(install,args.hosts))
    passed=all(h['status']=='passed' and h.get('ssh_exit_code')==0 for h in hosts)
    report=dict(phase='ep64_offline_environment',hosts=hosts,npu_tests_run=False,
                selected_hosts=args.hosts,selected_environments_ready=passed,
                all_environments_ready=passed and args.hosts==HOSTS,
                all_compilers_ready=all(h.get('cxx20_format_passed') for h in hosts))
    (base/'ep64-offline-install-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    if passed: print(json.dumps(report))
    else:
        compact=[{k:h[k] for k in ('host','status','failed_stage','reason','error_type','error_excerpt') if k in h} for h in hosts]
        print(json.dumps(dict(phase=report['phase'],hosts=compact)),file=sys.stderr)
    return 0 if passed else 1


if __name__=='__main__': raise SystemExit(main())
