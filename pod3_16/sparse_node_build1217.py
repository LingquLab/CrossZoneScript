"""只在新目录准备源码与CPU Host扩展；不初始化NPU，不执行性能用例。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import struct
import subprocess as sp
import tarfile

import pushonly_patch1217
from sparse_contract1217 import PIN,ROOT,RECIPE,SNAPSHOT,LIBRARY,ORIGINAL,DIAGNOSTIC,MEGA,PHASE,sha,patch_aclnn


def verify():
    saved=json.loads((SNAPSHOT/'ep32-build-source.json').read_text())
    assert saved['original_revision']==PIN and saved['push_only_diagnostic'] and saved['combine_route_stride']==2
    assert all(sha(SNAPSHOT/name)==value for name,value in saved['kernel_sha256'].items())
    assert all(sha(SNAPSHOT/name)==value for name,value in saved['host_source_sha256'].items())
    return saved


def prepare(node):
    assert node in (58,59) and platform.machine()=='aarch64'
    receipt=json.loads((RECIPE/'candidate-source.json').read_text())
    assert receipt['revision']==PIN and sha(RECIPE/'candidate.tar')==receipt['archive_sha256']
    if (SNAPSHOT/'ep32-build-source.json').is_file():saved=verify()
    else:
        reused_extraction=SNAPSHOT.exists()
        if reused_extraction:
            assert not (RECIPE/'host-build-state.json').exists() and not (SNAPSHOT/LIBRARY).exists(),'PREVIOUS_BUILD_REQUIRES_INSPECTION'
            assert not SNAPSHOT.is_symlink()
        assert shutil.disk_usage(ROOT).free>3*1024**3,'SPARSE_BUILD_SPACE_INSUFFICIENT'
        SNAPSHOT.mkdir(exist_ok=True)
        with tarfile.open(RECIPE/'candidate.tar') as archive:
            expected_files=set()
            for member in archive:
                assert member.isfile() or member.isdir()
                assert not member.name.startswith('/') and '..' not in Path(member.name).parts
                target=SNAPSHOT/member.name;assert target.resolve().is_relative_to(SNAPSHOT)
                assert not target.is_symlink()
                if member.isdir():target.mkdir(parents=True,exist_ok=True)
                else:
                    expected_files.add(member.name)
                    data=archive.extractfile(member).read()
                    if reused_extraction:assert target.is_file() and target.read_bytes()==data,'PARTIAL_SOURCE_DIFFERS_FROM_PINNED_ARCHIVE'
                    else:
                        target.parent.mkdir(parents=True,exist_ok=True)
                        with target.open('xb') as destination:destination.write(data)
                        target.chmod(member.mode&0o777)
            assert all(not path.is_symlink() for path in SNAPSHOT.rglob('*'))
            assert {str(path.relative_to(SNAPSHOT)) for path in SNAPSHOT.rglob('*') if path.is_file()}==expected_files,'UNEXPECTED_PARTIAL_SOURCE_FILES'
        formats={}
        normalized={}
        for name,expected in ORIGINAL.items():
            data=(SNAPSHOT/name).read_bytes();lf=data.replace(b'\r\n',b'\n')
            assert hashlib.sha256(lf).hexdigest()==expected,'SPARSE_CANDIDATE_SOURCE_MISMATCH'
            formats[name]=dict(raw_sha256=hashlib.sha256(data).hexdigest(),lf_normalized_sha256=expected,
                raw_bytes=len(data),crlf_count=data.count(b'\r\n'))
            normalized[name]=lf
        for name,data in normalized.items():(SNAPSHOT/name).write_bytes(data)
        assert all(sha(SNAPSHOT/name)==value for name,value in ORIGINAL.items()),'SPARSE_CANDIDATE_SOURCE_MISMATCH'
        manifest=json.loads((ROOT/'pod3-migration1217/source-manifest.json').read_text())['files']
        dependency_prefix='combine32-compare/pushonly1217-tokenmajor/third-party/'
        for name,record in manifest.items():
            if name.startswith(dependency_prefix):assert sha(Path('/home/cyj')/name)==record['sha256']
        dependency_files=0
        for name in ('deep-jit','magic_enum'):
            dependency=ROOT/'pushonly1217-tokenmajor/third-party'/name
            files=[path for path in dependency.rglob('*') if path.is_file()
                and not any(part in ('.git','__pycache__') for part in path.relative_to(dependency).parts) and path.suffix!='.pyc']
            assert files,'VERIFIED_DEPENDENCY_MISSING'
            for path in files:
                key=dependency_prefix+name+'/'+str(path.relative_to(dependency))
                assert key in manifest and sha(path)==manifest[key]['sha256'],'UNVERIFIED_DEPENDENCY_FILE'
            dependency_files+=len(files)
            target=SNAPSHOT/'third-party'/name
            assert not target.exists() or not any(target.iterdir())
            if target.exists():target.rmdir()
            shutil.copytree(ROOT/'pushonly1217-tokenmajor/third-party'/name,target,
                ignore=shutil.ignore_patterns('.git','__pycache__','*.pyc'))
        original={str(path.relative_to(SNAPSHOT)):sha(path) for path in (SNAPSHOT/'deep_gemm/include').rglob('*') if path.is_file()}
        mega,phase=pushonly_patch1217.patch_kernel((SNAPSHOT/MEGA).read_text(),(SNAPSHOT/PHASE).read_text())
        (SNAPSHOT/MEGA).write_text(mega);(SNAPSHOT/PHASE).write_text(phase)
        assert all(sha(SNAPSHOT/name)==value for name,value in DIAGNOSTIC.items())
        aclnn=SNAPSHOT/'csrc/apis/aclnn.hpp';aclnn.write_text(patch_aclnn(aclnn.read_text()))
        kernels={str(path.relative_to(SNAPSHOT)):sha(path) for path in (SNAPSHOT/'deep_gemm/include').rglob('*') if path.is_file()}
        assert {name for name in kernels if kernels[name]!=original[name]}=={MEGA,PHASE}
        host={str(path.relative_to(SNAPSHOT)):sha(path) for path in (SNAPSHOT/'csrc').rglob('*') if path.is_file()}
        host['setup.py']=sha(SNAPSHOT/'setup.py')
        saved=dict(original_revision=PIN,archive_sha256=receipt['archive_sha256'],push_only_diagnostic=True,
            combine_route_stride=2,kernel_sha256=kernels,original_kernel_sha256=original,host_source_sha256=host,
            local_host_changes=['CANN9.2.1: unavailable batched_syrk Host API stub'],dependency_files_verified=dependency_files,
            source_formats=formats,reused_archive_extraction=reused_extraction,
            host_extension_rebuilt=True,test_mode='EP16 push-only MTE; no Dispatch traffic, GMM, reduce, probe or restore')
        (SNAPSHOT/'ep32-build-source.json').write_text(json.dumps(saved,indent=2))
    return dict(stage='SPARSE_SOURCE_READY',node=node,revision=PIN,diagnostic_sha256=DIAGNOSTIC,
        archive_sha256=saved['archive_sha256'],lf_normalization_verified=True,
        reused_archive_extraction=saved['reused_archive_extraction'],new_npu_tests=0)


def install_extension(expected):
    saved=verify();library=SNAPSHOT/LIBRARY
    assert library.is_file() and sha(library)==expected
    header=library.read_bytes()[:20]
    assert header[:4]==b'\x7fELF' and struct.unpack('<H',header[18:20])[0]==183
    if 'extension_sha256' in saved:assert saved['extension_sha256']==expected
    saved['extension_sha256']=expected
    (SNAPSHOT/'ep32-build-source.json').write_text(json.dumps(saved,indent=2))
    return dict(stage='SPARSE_HOST_EXTENSION_READY',revision=PIN,extension_sha256=expected,
        extension_bytes=library.stat().st_size,host_extension_rebuilt=True,new_npu_tests=0,import_probe_run=False)


def build():
    saved=verify()
    if 'extension_sha256' in saved:return install_extension(saved['extension_sha256'])
    state=RECIPE/'host-build-state.json'
    assert not state.exists(),'PREVIOUS_HOST_BUILD_REQUIRES_INSPECTION'
    assert not (SNAPSHOT/LIBRARY).exists()
    state.write_text(json.dumps(dict(pid=os.getpid(),status='RUNNING')))
    runtime=ROOT/'pushonlyabba1217/ep16/recipe/run-image-pushonly1217.sh'
    assert sha(runtime)=='7dcf31f837e257e9b2f995e6892828e0eab35825d1741342b578d794fd080d8f'
    build_root=ROOT/'pod3sparse1217-host-build';build_root.mkdir()
    program='set -eo pipefail\nsource '+shlex.quote(str(ROOT/'pushonlyabba1217/ep16/recipe/run-env.sh'))+'\n'
    program+='export MAX_JOBS=2 DG_SKIP_BUILD=0 DG_USE_LOCAL_VERSION=0 CPATH="/usr/include${CPATH:+:$CPATH}"\n'
    program+='export CC="$ASCEND_HOME_PATH/tools/hcc/bin/aarch64-target-linux-gnu-gcc" CXX="$ASCEND_HOME_PATH/tools/hcc/bin/aarch64-target-linux-gnu-g++"\n'
    program+='export TMPDIR='+shlex.quote(str(build_root))+'\ncd '+shlex.quote(str(SNAPSHOT))+'\n'
    program+=shlex.join(['python3','setup.py','build_ext','--build-lib',str(build_root/'lib'),'--build-temp',str(build_root/'obj')])+'\n'
    with (RECIPE/'host-build.log').open('x') as log:
        result=sp.run(['timeout','-k','20s','840s','bash',str(runtime),'/bin/bash','-c',program],stdout=log,stderr=sp.STDOUT,timeout=890)
    state.write_text(json.dumps(dict(pid=os.getpid(),status='EXITED',exit_code=result.returncode)))
    assert result.returncode==0,'SPARSE_HOST_BUILD_FAILED'
    libraries=list((build_root/'lib/deep_gemm').glob('_C*.so'));assert len(libraries)==1
    shutil.copy2(libraries[0],SNAPSHOT/LIBRARY)
    return install_extension(sha(SNAPSHOT/LIBRARY))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--node',type=int,choices=(58,59),required=True)
    parser.add_argument('--prepare',action='store_true');parser.add_argument('--build',action='store_true');parser.add_argument('--install-sha')
    args=parser.parse_args()
    try:
        if args.prepare:result=prepare(args.node)
        elif args.build:assert args.node==58;result=build()
        else:result=install_extension(args.install_sha)
        print(json.dumps(result,separators=(',',':')),flush=True);return 0
    except Exception as error:
        print(json.dumps(dict(stage='SPARSE_BUILD_ERROR',node=args.node,error=type(error).__name__,detail=str(error)[:240],new_npu_tests=0)),flush=True)
        return 1


if __name__=='__main__':raise SystemExit(main())
