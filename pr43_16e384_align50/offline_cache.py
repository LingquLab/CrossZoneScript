"""CPU-only preparation of two fused kernels and both stock clock-alignment kernels."""
import copy
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

import cache_tools


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def prepare(task, cann):
    task, cann = Path(task), Path(cann)
    snapshot, cache = task / 'snapshot', task / 'jit'
    cache.mkdir(exist_ok=True)
    probe = task / 'workspace.cpp'
    probe.write_text('#include <cstdio>\n#include <deep_gemm/layout/mega_moe.hpp>\n'
                     'int main(){using namespace deep_gemm::mega_moe::layout;'
                     'constexpr Workspace w{Config{16,384,1,256,6,5120,2304}};'
                     'std::printf("%u %llu %u\\n",w.num_max_progress_blocks,'
                     '(unsigned long long)w.num_aligned_bytes,return_batch_width(256));}\n')
    subprocess.run(['g++','-std=c++20','-I'+str(snapshot/'deep_gemm/include'),str(probe),'-o',str(task/'workspace')],check=True,timeout=40)
    progress, workspace_bytes, batch_rows=map(int,subprocess.check_output([str(task/'workspace')],text=True).split())
    assert progress==217 and batch_rows==4
    generator=(snapshot/'csrc/jit_kernels/mega_moe.hpp').read_text()
    templates=re.findall(r'std::format\(R"\((.*?)\)"',generator,re.S)
    assert len(templates)==1
    clock_generator=(snapshot/'csrc/jit_kernels/clock_align.hpp').read_text()
    clocks=re.findall(r'jit->compile\("([^"]+)", R"\((.*?)\)"\)',clock_generator,re.S)
    assert {name for name,_ in clocks}=={'clock_sync','clock_sleep_until'} and len(clocks)==2
    version=re.search(r"__version__\s*=\s*['\"]([^'\"]+)",(snapshot/'deep_gemm/__init__.py').read_text())[1]
    info=cache_tools.compiler_info(cann)
    config=dict(python_library_root=str(snapshot/'deep_gemm'),extra_signature=version,
                include_dirs=[str(snapshot/'deep_gemm/include')],include_prefixes=['deep_gemm/'])
    options=dict(optimize_level='2',arch=3510,debug_info=False,dump_asm=False,
        bisheng_flags=['--cce-aicore-only','-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false'],
        linker_flags=['-m','aicorelinux','-Ttext','0','--no-mmap-output-file'],
        extra_bisheng_flags=['--cce-disable-vf-stack-reserved-ubuf','-std=c++20'],extra_linker_flags=[])
    kernels=[]
    for urma in (True,False):
        source=templates[0].format(int(urma),int(urma),16,384,1,256,6,5120,2304,'true',progress,'bfloat16_t','false','false',0,'false')
        current=copy.deepcopy(options)
        if urma:current['extra_bisheng_flags'].append('-std=c++17')
        kernels.append(('mega_moe',source,current,dict(combine_urma=urma,packed_combine=urma)))
    for name,source in clocks:
        kernels.append((name,source,copy.deepcopy(options),dict(clock_alignment=True)))
    entries=[]
    for name,source,current,labels in kernels:
        meta=dict(compiler_info=info,config=config,compiler_options=current)
        entry=name+'.'+cache_tools.cache_key(source,meta)
        final=cache/'cache'/entry;final.parent.mkdir(exist_ok=True)
        if not (final/'.committed').is_file():
            temporary=Path(tempfile.mkdtemp(prefix='offline-',dir=cache))
            (temporary/'kernel.asc').write_text(source)
            cf,lf=cache_tools.flags(current)
            commands=[[info['path'],*cf,'-I'+str(snapshot/'deep_gemm/include'),'-I'+str(cann/'aarch64-linux/asc/include/adv_api'),str(temporary/'kernel.asc'),'-o',str(temporary/'kernel.rel.o')],
                      [info['linker_path'],*lf,str(temporary/'kernel.rel.o'),'-o',str(temporary/'kernel.o')]]
            with (temporary/'build.log').open('w') as log:
                for argv in commands:
                    log.write(shlex.join(argv)+'\n');log.flush()
                    p=subprocess.run(argv,stdout=log,stderr=subprocess.STDOUT,timeout=180)
                    assert p.returncode==0,f'offline {name} failed: {temporary}/build.log'
            meta['command']=' && '.join(shlex.join(c) for c in commands)
            (temporary/'meta.json').write_text(json.dumps(meta,indent=2))
            (temporary/'kernel.rel.o').unlink();(temporary/'.committed').touch();temporary.rename(final)
        entries.append(dict(entry=entry,sha256=sha(final/'kernel.o'),**labels))
    runtime=cache_tools.make_guard(cann,cache)
    for name in ('bisheng','ld.lld'):
        p=subprocess.run([str(runtime/'bin'/name),'--forbidden-compile'],capture_output=True)
        assert p.returncode==78
    extension=next((snapshot/'deep_gemm').glob('_C*.so'))
    manifest=dict(snapshot=str(snapshot),extension_sha256=sha(extension),compiler_info=info,entries=entries,
        runtime_cann=str(runtime),npu_initialized=False,world=16,bs=256,num_experts=384,
        workspace_progress_blocks=progress,workspace_bytes=workspace_bytes,batch_rows=batch_rows,
        runtime_compile_guard_verified=True,clock_alignment=True,clock_align_lead_us=200000)
    (cache/'prepared.json').write_text(json.dumps(manifest,indent=2))
    return manifest


if __name__=='__main__':print(json.dumps(prepare(sys.argv[1],sys.argv[2])))
