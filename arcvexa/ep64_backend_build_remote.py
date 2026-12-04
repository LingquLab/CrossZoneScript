"""在独立工具链下编译固定 DeepEP-Ascend 并验证导入；不设置 NPU、不运行算子。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import tarfile
import urllib.request
import zipfile


ROOT=Path('/home/c00996840/ai/ArcVexa')
PYTHON=Path('/home/anaconda3/envs/arc-vexa/bin/python')
TOOL=ROOT/'.arcvexa/toolchains/gcc13'
BUILD_ONLY=globals().get('BUILD_ONLY',False)
CANN_ROOT=Path(globals().get('CANN_ROOT','/usr/local/Ascend/cann-9.2.0'))
HOST_SYSROOT=globals().get('HOST_SYSROOT',False)
HCOMM_COMPAT_HEADER=globals().get('HCOMM_COMPAT_HEADER','')


def main():
    assert os.geteuid()==0 and (ROOT/'REVISION').read_text().strip()=='323e1f5942b7cfb3eb856fc8c3a21f3881f2c151'
    cache=ROOT/'.arcvexa/packages/ep64-cxx'
    cache.mkdir(parents=True,exist_ok=True)
    receipt=ROOT/'run/scripts/ep64-deepep-build-result.json'
    stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    checkpoint=None
    if receipt.exists():
        assert RESUME, 'prior_backend_build_requires_inspection'
        checkpoint=json.loads(receipt.read_text())
        assert checkpoint['status']=='failed' and (checkpoint.get('cxx20_format_passed') or checkpoint.get('compiler_prepared'))
        assert checkpoint['compiler_archive_sha256']==PACKAGE['compiler_archive_sha256']
        prior=receipt.with_name('ep64-deepep-build-previous-'+stamp+'.json')
        assert not prior.exists()
        prior.write_text(json.dumps(checkpoint,indent=2))
    log_path=ROOT/'run/scripts'/('ep64-deepep-build_'+stamp+'.log')
    result=dict(status='failed',backend='deepep-ascend',npu_tests_run=False,build_only=BUILD_ONLY,
                cann_root=str(CANN_ROOT),host_sysroot='/' if HOST_SYSROOT else 'compiler_default',
                tests_run=False,build_products_executed=False,api_import_performed=False,
                compiler_archive_sha256=PACKAGE['compiler_archive_sha256'],build_inputs_sha256=PACKAGE['sha256'])
    if checkpoint: result['resumed_from']=dict(stage=checkpoint['failed_stage'],log=checkpoint['log'])
    stage='download_compiler_archive'
    signal.alarm(1450)
    with log_path.open('xb') as log:
        def run(argv,timeout=120,capture=False,data=None,env=None,cwd=ROOT,cann=False):
            if cann:
                argv=['bash','-c','source "$1" >/dev/null || exit $?; cann_home=$2; tool_lib=$3; python_lib=$4; shift 4; '
                      'export ASCEND_HOME_PATH="$cann_home" ASCEND_TOOLKIT_HOME="$cann_home"; '
                      'export LD_LIBRARY_PATH="$tool_lib:$python_lib:$cann_home/lib64:${LD_LIBRARY_PATH:-}"; exec "$@"',
                      'arcvexa-build',str(CANN_ROOT/'set_env.sh'),str(CANN_ROOT),str(TOOL/'lib'),str(PYTHON.parent.parent/'lib'),*map(str,argv)]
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
            assert PACKAGE['archive_basename'] in ('gcc13-build-inputs.tar','gcc13-build-inputs-elfutils.tar')
            archive=cache/PACKAGE['archive_basename']
            if not archive.exists():
                incoming=archive.with_suffix('.incoming')
                opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open('http://141.62.19.18:24862/'+archive.name,timeout=30) as source,incoming.open('xb') as output:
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
            if TOOL.exists():
                assert checkpoint, 'existing_toolchain_requires_inspection'
                installed=json.loads((TOOL/'arcvexa-source.json').read_text())
                assert installed['compiler']=='13.4.0' and installed['archive_sha256']==PACKAGE['compiler_archive_sha256']
            else:
                explicit=cache/'explicit-local.txt'
                explicit.write_text('@EXPLICIT\n'+'\n'.join((cache/item['fn']).as_uri() for item in manifest['packages'])+'\n')
                run(['/home/anaconda3/bin/conda','create','--offline','--yes','--no-default-packages','--prefix',TOOL,'--file',explicit],timeout=240)
            stage='install_elfutils_dependencies'
            extras_path=cache/'elfutils-manifest.json'
            extras=json.loads(extras_path.read_text())['packages']
            assert any(item['name']=='elfutils' and item['version']=='0.192' for item in extras)
            for item in extras:
                assert Path(item['fn']).name==item['fn']
                path=cache/item['fn']
                assert path.stat().st_size==item['size']
                with path.open('rb') as stream: assert hashlib.file_digest(stream,'sha256').hexdigest()==item['sha256']
            extra_hash=hashlib.sha256(extras_path.read_bytes()).hexdigest()
            extra_receipt=TOOL/'arcvexa-elfutils-source.json'
            if extra_receipt.exists():
                assert json.loads(extra_receipt.read_text())['manifest_sha256']==extra_hash
            else:
                explicit_extra=cache/'explicit-elfutils.txt'
                explicit_extra.write_text('@EXPLICIT\n'+'\n'.join((cache/item['fn']).as_uri() for item in extras)+'\n')
                run(['/home/anaconda3/bin/conda','install','--offline','--yes','--prefix',TOOL,'--file',explicit_extra],timeout=240)
                extra_receipt.write_text(json.dumps(dict(manifest_sha256=extra_hash)))
            compiler=TOOL/'bin/aarch64-conda-linux-gnu-c++'
            assert compiler.is_file()
            env=dict(os.environ,PATH=str(TOOL/'bin')+':'+str(PYTHON.parent)+':'+os.environ.get('PATH',''),
                     CXX=str(compiler),CC=str(TOOL/'bin/aarch64-conda-linux-gnu-cc'),MAX_JOBS='2',
                     CPPFLAGS='-I'+str(TOOL/'include'),CPLUS_INCLUDE_PATH=str(TOOL/'include'),
                     LD_LIBRARY_PATH=str(TOOL/'lib')+':'+str(PYTHON.parent.parent/'lib')+':'+os.environ.get('LD_LIBRARY_PATH',''))
            env.pop('PYTHONHOME',None)
            env.pop('PYTHONPATH',None)
            stage='prepare_build_compiler'
            build=ROOT/'.arcvexa/build/ep64'
            build.mkdir(parents=True,exist_ok=True)
            extra_flags=['--sysroot=/'] if HOST_SYSROOT else []
            if HOST_SYSROOT:
                assert all(Path(p).is_file() for p in ('/usr/include/stdlib.h','/usr/lib64/libc.so','/usr/lib64/crti.o','/usr/lib64/crtn.o'))
                # This conda target does not discover openEuler's lib64 startup objects with --sysroot=/ alone.
                # Keep GCC 13's libstdc++ ahead of the host libraries added by -B.
                extra_flags+=['-B/usr/lib64/','-L'+str(TOOL/'lib')]
                paths=[str(CANN_ROOT/'lib64'),'/usr/lib64','/usr/local/Ascend/driver/lib64/driver',
                       '/usr/local/Ascend/driver/lib64/common',str(TOOL/'lib')]
                extra_flags.append('-Wl,-rpath-link,'+':'.join(paths))
            if HCOMM_COMPAT_HEADER:
                assert CANN_ROOT==Path('/home/Ascend/cann-9.2.0')
                lib=CANN_ROOT/'lib64/libhcomm.so'
                with lib.open('rb') as stream:
                    lib_hash=hashlib.file_digest(stream,'sha256').hexdigest()
                assert lib_hash=='a84d76e3d408cfcdbff2662823cd3b049b7ea638eb8ed421f22f052efb46d6c8'
                exported=run(['nm','-D','--defined-only',lib],capture=True)
                assert any(line.rsplit(None,1)[-1].split('@')[0]=='HcommChannelGetRemoteMems' for line in exported.splitlines() if line.strip())
                header=build/'hcomm_remote_mems_compat.hpp'
                header.write_text(HCOMM_COMPAT_HEADER)
                result.update(hcomm_library_sha256=lib_hash,hcomm_compat_declaration=str(header),
                              hcomm_compat_declaration_sha256=hashlib.sha256(header.read_bytes()).hexdigest())
            if extra_flags or HCOMM_COMPAT_HEADER:
                for language,real in [('cxx',compiler),('cc',TOOL/'bin/aarch64-conda-linux-gnu-cc')]:
                    flags=list(extra_flags)
                    if language=='cxx' and HCOMM_COMPAT_HEADER:
                        flags+=['-I'+str(CANN_ROOT/'include'),'-include',str(header)]
                    wrapper_text='#!/bin/sh\nexec '+shlex.join([str(real),*flags])+' "$@"\n'
                    wrapper_hash=hashlib.sha256(wrapper_text.encode()).hexdigest()[:12]
                    wrapper=build/('compiler-'+language+'-'+wrapper_hash+'.sh')
                    wrapper.write_text(wrapper_text)
                    wrapper.chmod(0o755)
                    env['CXX' if language=='cxx' else 'CC']=str(wrapper)
                result['build_compiler_wrapper']=env['CXX']
            result.update(compiler_prepared=True,compiler_include=str(TOOL/'include'),compiler=str(compiler),
                          compiler_version=run([compiler,'--version'],env=env,capture=True).splitlines()[0])
            if not BUILD_ONLY:
                stage='verify_cxx20_format'
                run([compiler,*(['--sysroot=/'] if HOST_SYSROOT else []),'-std=c++20','-x','c++','-','-o',build/'format-gcc13'],
                    data=b'#include <elfutils/libdwfl.h>\n#include <format>\nint main(){Dwfl_Callbacks c{};return std::format("{}",7)!="7" || c.find_elf!=nullptr;}\n',env=env)
                run([build/'format-gcc13'],env=env)
                run([PYTHON,'-I','-B','-c','import ctypes,os; lib=ctypes.CDLL("libdw.so.1",mode=os.RTLD_NOW); assert hasattr(lib,"dwfl_begin")'],env=env)
                result.update(cxx20_format_passed=True,elfutils_headers_passed=True,elfutils_library_loaded=True,build_products_executed=True)
            else:
                assert (TOOL/'include/elfutils/libdwfl.h').is_file(), 'elfutils_header_missing'
                result['standalone_probes']='skipped_build_only'
            (TOOL/'arcvexa-source.json').write_text(json.dumps(dict(archive_sha256=PACKAGE['compiler_archive_sha256'],compiler='13.4.0')))
            stage='repair_python_build_tools'
            build_wheels=json.loads((cache/'build-wheels.json').read_text())['wheels']
            assert {(item['name'],item['version']) for item in build_wheels}=={('setuptools','79.0.1'),('wheel','0.47.0')}
            for item in build_wheels:
                path=cache/item['filename']
                assert Path(item['filename']).name==item['filename'] and path.stat().st_size==item['size']
                with path.open('rb') as stream: assert hashlib.file_digest(stream,'sha256').hexdigest()==item['sha256']
            if not checkpoint or not checkpoint.get('python_build_backend_import_passed'):
                run([PYTHON,'-I','-m','pip','install','--no-index','--no-deps','--force-reinstall',
                     *[cache/item['filename'] for item in build_wheels]],env=env,timeout=90)
            if not BUILD_ONLY:
                stage='verify_python_build_backend'
                verify='import importlib.metadata as m,json,setuptools,setuptools.build_meta,wheel; assert setuptools.__version__=="79.0.1" and m.version("wheel")=="0.47.0"; print(json.dumps(dict(setuptools=setuptools.__version__,setuptools_file=setuptools.__file__,wheel_file=wheel.__file__)))'
                result['python_build_tools']=json.loads(run([PYTHON,'-I','-B','-c',verify],env=env,capture=True))
                result['python_build_backend_import_passed']=True
            stage='verify_backend_revision'
            source=ROOT/'third_party/DeepEP-Ascend'
            revision=run(['git','rev-parse','HEAD'],cwd=source,capture=True)
            assert revision=='f5ea3045ba7f5c181b10f804f1eabd572db7b431'
            assert run(['git','rev-parse','HEAD'],cwd=source/'third-party/deep_jit',capture=True)=='b1221a174422116944f8566287786b54e1ed32f6'
            assert not run(['git','status','--porcelain'],cwd=source,capture=True)
            wheel_dir=ROOT/'.arcvexa/packages/ep64-deepep'
            wheel_dir.mkdir(parents=True,exist_ok=True)
            stage='build_deepep_wheel'
            existing=list(wheel_dir.glob('*.whl'))
            if existing:
                assert checkpoint and len(existing)==1 and checkpoint.get('wheel')==str(existing[0])
                assert checkpoint.get('cann_root','/usr/local/Ascend/cann-9.2.0')==str(CANN_ROOT)
                assert checkpoint.get('host_sysroot','compiler_default')==result['host_sysroot']
                assert checkpoint.get('hcomm_compat_declaration_sha256')==result.get('hcomm_compat_declaration_sha256')
                with existing[0].open('rb') as stream: assert hashlib.file_digest(stream,'sha256').hexdigest()==checkpoint['wheel_sha256']
            else:
                run([PYTHON,'-m','pip','wheel','--no-index','--no-deps','--no-build-isolation','--wheel-dir',wheel_dir,source],
                    env=env,timeout=900,cann=True)
            wheels=list(wheel_dir.glob('*.whl'))
            assert len(wheels)==1
            wheel=wheels[0]
            with wheel.open('rb') as stream: wheel_hash=hashlib.file_digest(stream,'sha256').hexdigest()
            result.update(wheel=str(wheel),wheel_sha256=wheel_hash)
            stage='inspect_wheel_elf'
            with zipfile.ZipFile(wheel) as package:
                extensions=[name for name in package.namelist() if name.startswith('deep_ep/_C.') and name.endswith('.so')]
                assert len(extensions)==1, 'native_extension_missing_or_ambiguous'
                binary=package.read(extensions[0])
            assert binary[:6]==b'\x7fELF\x02\x01' and int.from_bytes(binary[18:20],'little')==183, 'extension_not_aarch64_elf64'
            fd=os.memfd_create('arcvexa-wheel-static-inspection')
            try:
                with os.fdopen(os.dup(fd),'wb') as stream: stream.write(binary)
                dynamic=run(['readelf','-d','/proc/'+str(os.getpid())+'/fd/'+str(fd)],capture=True)
                assert '[libhcomm.so]' in dynamic and str(CANN_ROOT/'lib64') in dynamic, 'extension_cann_dependency_or_runpath_missing'
            finally:
                os.close(fd)
            result['native_artifact']=dict(member=extensions[0],architecture='aarch64',bytes=len(binary),
                hcomm_dependency_present=True,cann_runpath=str(CANN_ROOT/'lib64'),inspection='static_only')
            result.update(status='passed',native_build_passed=True,backend_revision=revision,compiler_lib=str(TOOL/'lib'))
            if BUILD_ONLY:
                result['runtime_validation']='not_run_user_requested_build_only'
            else:
                target=PYTHON.parent.parent/'lib/arcvexa/backends/deepep-ascend'
                stage='install_deepep_wheel'
                run([PYTHON,'-m','pip','install','--no-index','--no-deps','--upgrade','--target',target,wheel],env=env,timeout=90,cann=True)
                stage='import_backend_api'
                env['PYTHONPATH']=str(target)
                probe='import json,torch,torch_npu,deep_ep; from deep_ep import EPBuffer; assert callable(EPBuffer.dispatch) and callable(EPBuffer.combine); print(json.dumps(dict(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),module=deep_ep.__file__)))'
                imported=json.loads(run([PYTHON,'-B','-c',probe],env=env,timeout=90,capture=True,cann=True))
                result.update(api_import_passed=True,api_import_performed=True,imported=imported)
        except Exception as error:
            result.update(status='failed',failed_stage=stage,error_type=type(error).__name__,reason=str(error) if isinstance(error,AssertionError) else 'see_saved_log')
    text=log_path.read_text(errors='replace')
    diagnostics=[line[:320] for line in text.splitlines() if re.search(r'error:|fatal error|cannot find|undefined reference|not found|ImportError|ModuleNotFoundError|RuntimeError|GLIBCXX|CondaError',line)
                 and not re.search(r'password|secret|Authorization|PRIVATE KEY',line,re.I)]
    if result['status']!='passed': result['error_excerpt']=list(dict.fromkeys(diagnostics[:3]+diagnostics[-2:]))
    shutil.copyfile(log_path,ROOT/'run/scripts/ep64-deepep-build_final.log')
    result['log']=str(log_path)
    receipt.write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
    return 0 if result['status']=='passed' else 1


if __name__=='__main__': raise SystemExit(main())
