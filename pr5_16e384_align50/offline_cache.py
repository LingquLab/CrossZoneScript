"""Compile stock PR5 TileXR full URMA/MTE variants and clock kernels on CPU only."""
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
from sdk_check import SDK_INCLUDE


FIELDS=('dispatch_urma_write_batched','dispatch_urma_write_peer_owner','dispatch_urma_window',
        'dispatch_urma_route_cache','dispatch_urma_first_block','dispatch_urma_reclaim_batches',
        'dispatch_urma_direct_first_x','dispatch_urma_post_only','dispatch_urma_first_block_mte',
        'dispatch_urma_merge_payload','dispatch_urma_expert_segments','dispatch_urma_interleave_pull',
        'dispatch_urma_prioritize_epilogue','dispatch_urma_pack_after_recv_counts')


def workspace_probe(snapshot):
    host=(snapshot/'csrc/apis/mega_moe.hpp').read_text()
    function=re.search(r'static ep64_dispatch::layout::Workspace get_dispatch_workspace\(.*?\n\}',host,re.S)[0]
    expression=re.search(r'return\s+(\{\{.*?\});',function,re.S)[1]
    values=','.join('static_cast<unsigned>(w.'+name+')' for name in FIELDS)
    return ('#include <cstdio>\n#include <deep_gemm/layout/mega_moe.hpp>\n'
        '#include <deep_gemm/ep64_dispatch/layout.hpp>\nusing namespace deep_gemm;\n'
        'constexpr ep64_dispatch::layout::Workspace make(const mega_moe::layout::Config& config,'
        'uint32_t num_max_progress_blocks=0){return '+expression+';}\n'
        'int main(){constexpr auto w=make({16,384,1,256,6,5120,2304});'
        'std::printf("%u %llu %u\\n",w.num_max_progress_blocks,(unsigned long long)w.num_aligned_bytes,'
        'ep64_dispatch::layout::return_batch_width(256));'
        'std::printf("'+' '.join(['%u']*len(FIELDS))+'\\n",'+values+');}\n')


def prepare(task,cann):
    task,cann=Path(task),Path(cann)
    snapshot,cache=task/'snapshot',task/'jit';cache.mkdir(exist_ok=True)
    probe=task/'workspace.cpp';probe.write_text(workspace_probe(snapshot))
    subprocess.run(['g++','-std=c++20','-I'+str(snapshot/'deep_gemm/include'),str(probe),'-o',str(task/'workspace')],check=True,timeout=40)
    lines=subprocess.check_output([str(task/'workspace')],text=True).splitlines()
    progress,workspace_bytes,batch_rows=map(int,lines[0].split());values=list(map(int,lines[1].split()))
    assert progress==217 and batch_rows==4 and len(values)==14
    flag_strings=[str(value) if i==2 else 'true' if value else 'false' for i,value in enumerate(values)]
    templates=re.findall(r'std::format\(R"\((.*?)\)"',(snapshot/'csrc/jit_kernels/mega_moe.hpp').read_text(),re.S)
    dispatch=[t for t in templates if 'deep_gemm::ep64_dispatch::{}<' in t]
    assert len(dispatch)==1
    body=dispatch[0].format('mega_moe_impl',16,384,1,256,6,5120,2304,'true',progress,'bfloat16_t','false',*flag_strings)
    clocks=re.findall(r'jit->compile\("([^"]+)", R"\((.*?)\)"\)',(snapshot/'csrc/jit_kernels/clock_align.hpp').read_text(),re.S)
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
        source='#define DEEP_GEMM_TILEXR_OP_MODE 0\n#define DEEP_GEMM_DISPATCH_TILEXR 1\n'+body
        if urma:source='#define DEEP_GEMM_COMBINE_TILEXR 1\n'+source
        current=copy.deepcopy(options);current['extra_bisheng_flags']+=['-std=c++17','-I'+str(SDK_INCLUDE)]
        kernels.append(('mega_moe_dispatch_urma',source,current,dict(combine_urma=urma,packed_combine=urma)))
    for name,source in clocks:kernels.append((name,source,copy.deepcopy(options),dict(clock_alignment=True)))
    entries=[]
    for name,source,current,labels in kernels:
        meta=dict(compiler_info=info,config=config,compiler_options=current)
        entry=name+'.'+cache_tools.cache_key(source,meta)
        final=cache/'cache'/entry;final.parent.mkdir(exist_ok=True)
        if not (final/'.committed').is_file():
            temporary=Path(tempfile.mkdtemp(prefix='offline-',dir=cache));(temporary/'kernel.asc').write_text(source)
            cf,lf=cache_tools.flags(current)
            commands=[[info['path'],*cf,'-I'+str(snapshot/'deep_gemm/include'),'-I'+str(cann/'aarch64-linux/asc/include/adv_api'),str(temporary/'kernel.asc'),'-o',str(temporary/'kernel.rel.o')],
                      [info['linker_path'],*lf,str(temporary/'kernel.rel.o'),'-o',str(temporary/'kernel.o')]]
            with (temporary/'build.log').open('w') as log:
                for argv in commands:
                    log.write(shlex.join(argv)+'\n');log.flush()
                    p=subprocess.run(argv,stdout=log,stderr=subprocess.STDOUT,timeout=180)
                    assert p.returncode==0,f'offline {name} failed: {temporary}/build.log'
            meta['command']=' && '.join(shlex.join(c) for c in commands)
            (temporary/'meta.json').write_text(json.dumps(meta,indent=2));(temporary/'kernel.rel.o').unlink()
            (temporary/'.committed').touch();temporary.rename(final)
        entries.append(dict(entry=entry,sha256=hashlib.sha256((final/'kernel.o').read_bytes()).hexdigest(),**labels))
    runtime=cache_tools.make_guard(cann,cache)
    for name in ('bisheng','ld.lld'):
        assert subprocess.run([str(runtime/'bin'/name),'--forbidden-compile'],capture_output=True).returncode==78
    extension=next((snapshot/'deep_gemm').glob('_C*.so'))
    manifest=dict(snapshot=str(snapshot),extension_sha256=hashlib.sha256(extension.read_bytes()).hexdigest(),
        compiler_info=info,entries=entries,runtime_cann=str(runtime),npu_initialized=False,world=16,bs=256,num_experts=384,
        workspace_progress_blocks=progress,workspace_bytes=workspace_bytes,dispatch_flags=dict(zip(FIELDS,values)),
        batch_rows=batch_rows,runtime_compile_guard_verified=True,clock_alignment=True,clock_align_lead_us=200000)
    (cache/'prepared.json').write_text(json.dumps(manifest,indent=2));return manifest


if __name__=='__main__':print(json.dumps(prepare(sys.argv[1],sys.argv[2])))
