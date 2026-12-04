"""在独立工具链下编译固定 DeepEP-Ascend 并验证导入；不设置 NPU、不运行算子。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tarfile
import urllib.request


ROOT=Path('/home/c00996840/ai/ArcVexa')
PYTHON=Path('/home/anaconda3/envs/arc-vexa/bin/python')
TOOL=ROOT/'.arcvexa/toolchains/gcc13'


def main():
    assert os.geteuid()==0 and (ROOT/'REVISION').read_text().strip()=='323e1f5942b7cfb3eb856fc8c3a21f3881f2c151'
    cache=ROOT/'.arcvexa/packages/ep64-cxx'
    cache.mkdir(parents=True,exist_ok=True)
    receipt=ROOT/'run/scripts/ep64-deepep-build-result.json'
    assert not receipt.exists(), 'prior_backend_build_requires_inspection'
    stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    log_path=ROOT/'run/scripts'/('ep64-deepep-build_'+stamp+'.log')
    result=dict(status='failed',backend='deepep-ascend',npu_tests_run=False,compiler_archive_sha256=PACKAGE['sha256'])
    stage='download_compiler_archive'
    signal.alarm(1450)
    with log_path.open('xb') as log:
        def run(argv,timeout=120,capture=False,data=None,env=None,cwd=ROOT,cann=False):
            if cann:
                argv=['bash','-c','source "$1" >/dev/null || exit $?; tool_lib=$2; python_lib=$3; shift 3; '
                      'export LD_LIBRARY_PATH="$tool_lib:$python_lib:${LD_LIBRARY_PATH:-}"; exec "$@"',
                      'arcvexa-build','/usr/local/Ascend/cann-9.2.0/set_env.sh',str(TOOL/'lib'),str(PYTHON.parent.parent/'lib'),*map(str,argv)]
            p=subprocess.Popen(list(map(str,argv)),cwd=cwd,env=env,stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                               stdout=subprocess.PIPE if capture else log,stderr=log,start_new_session=True)
            try: output,_=p.communicate(input=data,timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid,signal.SIGTERM)
                try: p.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid,signal.SIGKILL)
                    p.communicate(timeout=10)
                raise
            assert p.returncode==0, 'command_exit_'+str(p.returncode)
            return output.decode().strip() if capture else None
        try:
            archive=cache/'gcc13-packages.tar'
            if not archive.exists():
                incoming=cache/'gcc13-packages.incoming'
                opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open('http://141.62.19.18:24862/gcc13-packages.tar',timeout=30) as source,incoming.open('xb') as output:
                    assert source.status==200 and int(source.headers['Content-Length'])==PACKAGE['size']
                    shutil.copyfileobj(source,output,1024*1024)
                incoming.rename(archive)
            with archive.open('rb') as source: assert hashlib.file_digest(source,'sha256').hexdigest()==PACKAGE['sha256']
            assert archive.stat().st_size==PACKAGE['size']
            stage='verify_compiler_packages'
            with tarfile.open(archive) as bundle:
                assert all(member.isfile() and Path(member.name).name==member.name for member in bundle)
                bundle.extractall(cache,filter='data')
            manifest=json.loads((cache/'manifest.json').read_text())
            assert manifest['compiler']=='13.4.0' and manifest['glibc_target']=='2.28' and len(manifest['packages'])==19
            for item in manifest['packages']:
                assert Path(item['fn']).name==item['fn']
                path=cache/item['fn']
                assert path.stat().st_size==item['size']
                with path.open('rb') as source: assert hashlib.file_digest(source,'sha256').hexdigest()==item['sha256']
            stage='install_offline_toolchain'
            assert not TOOL.exists(), 'existing_toolchain_requires_inspection'
            explicit=cache/'explicit-local.txt'
            explicit.write_text('@EXPLICIT\n'+'\n'.join((cache/item['fn']).as_uri() for item in manifest['packages'])+'\n')
            run(['/home/anaconda3/bin/conda','create','--offline','--yes','--no-default-packages','--prefix',TOOL,'--file',explicit],timeout=240)
            compiler=TOOL/'bin/aarch64-conda-linux-gnu-c++'
            assert compiler.is_file()
            env=dict(os.environ,PATH=str(TOOL/'bin')+':'+str(PYTHON.parent)+':'+os.environ.get('PATH',''),
                     CXX=str(compiler),CC=str(TOOL/'bin/aarch64-conda-linux-gnu-cc'),MAX_JOBS='2',
                     LD_LIBRARY_PATH=str(TOOL/'lib')+':'+str(PYTHON.parent.parent/'lib')+':'+os.environ.get('LD_LIBRARY_PATH',''))
            env.pop('PYTHONHOME',None)
            env.pop('PYTHONPATH',None)
            stage='verify_cxx20_format'
            build=ROOT/'.arcvexa/build/ep64'
            build.mkdir(parents=True,exist_ok=True)
            run([compiler,'-std=c++20','-x','c++','-','-o',build/'format-gcc13'],data=b'#include <format>\nint main(){return std::format("{}",7)!="7";}\n',env=env)
            run([build/'format-gcc13'],env=env)
            result.update(cxx20_format_passed=True,compiler=str(compiler),compiler_version=run([compiler,'--version'],env=env,capture=True).splitlines()[0])
            (TOOL/'arcvexa-source.json').write_text(json.dumps(dict(archive_sha256=PACKAGE['sha256'],compiler='13.4.0')))
            stage='verify_backend_revision'
            source=ROOT/'third_party/DeepEP-Ascend'
            revision=run(['git','rev-parse','HEAD'],cwd=source,capture=True)
            assert revision=='f5ea3045ba7f5c181b10f804f1eabd572db7b431'
            assert run(['git','rev-parse','HEAD'],cwd=source/'third-party/deep_jit',capture=True)=='b1221a174422116944f8566287786b54e1ed32f6'
            assert not run(['git','status','--porcelain'],cwd=source,capture=True)
            wheel_dir=ROOT/'.arcvexa/packages/ep64-deepep'
            wheel_dir.mkdir(parents=True,exist_ok=True)
            assert not list(wheel_dir.glob('*.whl'))
            stage='build_deepep_wheel'
            run([PYTHON,'-m','pip','wheel','--no-index','--no-deps','--no-build-isolation','--wheel-dir',wheel_dir,source],
                env=env,timeout=900,cann=True)
            wheels=list(wheel_dir.glob('*.whl'))
            assert len(wheels)==1
            wheel=wheels[0]
            with wheel.open('rb') as stream: wheel_hash=hashlib.file_digest(stream,'sha256').hexdigest()
            target=PYTHON.parent.parent/'lib/arcvexa/backends/deepep-ascend'
            stage='install_deepep_wheel'
            run([PYTHON,'-m','pip','install','--no-index','--no-deps','--upgrade','--target',target,wheel],env=env,timeout=90,cann=True)
            stage='import_backend_api'
            env['PYTHONPATH']=str(target)
            probe='import json,torch,torch_npu,deep_ep; from deep_ep import EPBuffer; assert callable(EPBuffer.dispatch) and callable(EPBuffer.combine); print(json.dumps(dict(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),module=deep_ep.__file__)))'
            imported=json.loads(run([PYTHON,'-B','-c',probe],env=env,timeout=90,capture=True,cann=True))
            result.update(status='passed',native_build_passed=True,api_import_passed=True,backend_revision=revision,
                          wheel=str(wheel),wheel_sha256=wheel_hash,imported=imported,compiler_lib=str(TOOL/'lib'))
        except Exception as error:
            result.update(failed_stage=stage,error_type=type(error).__name__,reason=str(error) if isinstance(error,AssertionError) else 'see_saved_log')
    text=log_path.read_text(errors='replace')
    diagnostics=[line[:240] for line in text.splitlines() if re.search(r'error:|fatal error|ImportError|RuntimeError|GLIBCXX|CondaError',line)
                 and not re.search(r'password|secret|Authorization|PRIVATE KEY',line,re.I)]
    if result['status']!='passed': result['error_excerpt']=diagnostics[-5:]
    shutil.copyfile(log_path,ROOT/'run/scripts/ep64-deepep-build_final.log')
    result['log']=str(log_path)
    receipt.write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
    return 0 if result['status']=='passed' else 1


if __name__=='__main__': raise SystemExit(main())
