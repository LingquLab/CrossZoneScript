"""Compile both pinned Dispatch implementations without launching NPU work."""
import hashlib
import io
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile

ROOT=Path('/mnt/share/ep64-flash-region-x/dispatch-direct-builds')


def sha(data):return hashlib.sha256(data).hexdigest()


def unpack(data,directory):
    directory.mkdir(parents=True,exist_ok=True)
    assert not any(directory.iterdir()),str(directory)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:archive.extractall(directory,filter='data')


def compiler_metadata():
    roots=[Path('/deepep-test/queued-perf-runs/queued-baselines-20261204T144214Z/block_0_historical/node_2/jit'),
           Path('/deepep-test/allgather-runs/route-allgather-20261204T112030Z')]
    for root in roots:
        for path in sorted(root.rglob('meta.json')):
            source=path.with_name('kernel.asc')
            if source.is_file() and 'mega_moe_impl<' in source.read_text():
                value=json.loads(path.read_text());assert int(value['compiler_options']['arch'])==3510
                return value
    raise RuntimeError('Saved target compiler metadata not found')


def main(request):
    root=ROOT/request['candidate_commit'];root.mkdir(parents=True,exist_ok=False)
    (root/'compile.started.json').write_text(json.dumps(request,indent=2))
    data=sys.stdin.buffer.read();assert sha(data)==request['bundle_sha256']
    (root/'source-bundle.tar.gz').write_bytes(data)
    unpack(data,root/'bundle')
    manifest=json.loads((root/'bundle/manifest.json').read_text())
    assert manifest['candidate_commit']==request['candidate_commit']
    for name,digest in manifest['archives'].items():assert sha((root/'bundle'/name).read_bytes())==digest,name
    meta=compiler_metadata()
    compiler=Path(meta['compiler_info']['path']);linker=Path(meta['compiler_info']['linker_path'])
    assert compiler.name=='bisheng' and linker.name=='ld.lld'
    includes=[word[2:] for word in shlex.split(meta['command']) if word.startswith('-I')]
    hcomm_headers=[]
    for directory in [Path('/usr/local/Ascend/cann/include'),Path(includes[-1])]:
        if directory.is_dir():hcomm_headers.extend(directory.rglob('hcomm.h'))
    hcomm_headers=[p for p in hcomm_headers if p.parent.name=='hcomm']
    assert hcomm_headers,'Target hcomm/hcomm.h was not found in CANN or the saved SDK include root'
    hcomm_root=hcomm_headers[0].parent.parent
    result=dict(candidate_commit=request['candidate_commit'],base_commit=manifest['base_commit'],
        bundle_sha256=request['bundle_sha256'],target_arch=3510,cpp_standard=17,npu_work_started=False,
        hcomm_header_sha256=sha(hcomm_headers[0].read_bytes()),compilations=[])
    for arm in ('baseline','candidate'):
        source=root/arm;unpack((root/'bundle'/f'{arm}.tar.gz').read_bytes(),source)
        for name,commit in manifest['submodules'].items():
            unpack((root/'bundle'/f'{name}.tar.gz').read_bytes(),source/'third-party'/name)
        for trace in (False,True):
            directory=root/f'{arm}-trace{int(trace)}';directory.mkdir()
            kernel=directory/'kernel.asc';obj=directory/'kernel.rel.o';binary=directory/'kernel.o'
            entry='mega_moe_impl_trace' if trace else 'mega_moe_impl'
            args='64,384,1,1024,6,5120,2304,true,0,bfloat16_t,false,false,true,2,true,false,false,false,true,true,true,true,true,true,true'
            kernel.write_text('#include <deep_gemm/ep64_dispatch/mega_moe.hpp>\nstatic void __instantiate() {\n'
                'auto p=reinterpret_cast<void*>(&deep_gemm::ep64_dispatch::'+entry+'<'+args+'>);\n}\n')
            command=[str(compiler),'-O2','--npu-arch=dav-3510','--cce-aicore-only',
                '-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false',
                '--cce-disable-vf-stack-reserved-ubuf','-std=c++17',
                '-I'+str(source/'deep_gemm/include'),'-I'+str(hcomm_root),
                *['-I'+path for path in includes],str(kernel),'-o',str(obj)]
            link=[str(linker),'-m','aicorelinux','-Ttext','0','--no-mmap-output-file',str(obj),'-o',str(binary)]
            shell='set -e\nsource /usr/local/Ascend/cann/set_env.sh\n'+shlex.join(command)+'\n'+shlex.join(link)
            (directory/'command.txt').write_text(shell)
            with (directory/'compile.log').open('w') as log:
                execution=subprocess.run(['bash','-lc',shell],stdout=log,stderr=subprocess.STDOUT,timeout=360)
            row=dict(arm=arm,phase_trace=trace,exit_code=execution.returncode,log=str(directory/'compile.log'))
            if execution.returncode:
                row['errors']=[line[:600] for line in (directory/'compile.log').read_text(errors='replace').splitlines()
                               if any(token in line for token in ('error:','fatal error','undefined symbol','LLVM ERROR'))][:12]
            else:row.update(bytes=binary.stat().st_size,sha256=sha(binary.read_bytes()))
            result['compilations'].append(row)
            if execution.returncode:
                result['ok']=False;(root/'compile-result.json').write_text(json.dumps(result,indent=2));return result
    result['ok']=True;(root/'compile-result.json').write_text(json.dumps(result,indent=2));return result


if __name__=='__main__':
    try:
        result=main(json.loads(sys.argv[1]));print(json.dumps(result));sys.exit(0 if result['ok'] else 1)
    except Exception as error:
        print(json.dumps(dict(ok=False,reason=type(error).__name__,detail=str(error)[:500],npu_work_started=False)))
        sys.exit(1)
