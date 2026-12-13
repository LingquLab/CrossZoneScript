"""仅在既有容器的独立目录对照编译原生writer，不导入运行库、不启动NPU。"""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import uuid


def safe(line):
    if re.search(r'(?i)password|secret|bearer|api[_-]?key|access[_-]?token|authorization',line):return '[sensitive line omitted]'
    return ''.join(c for c in line if c.isprintable())[:700]


def patch_writer(source):
    changes=[
        ('    AscendC::Hcomm<AscendC::COMM_PROTOCOL_UB_CTP> comm_;',
         '    AscendC::Hcomm<AscendC::COMM_PROTOCOL_UB_CTP> comm_;\n    AscendC::LocalTensor<uint8_t> batch_buffer_;'),
        ('        const auto status = comm_.Init(scratch, kDispatchWriteWorkspaceBytes);',
         '        AscendC::TBuffAddr address{};\n        address.dataLen = kDispatchWriteWorkspaceBytes;\n        address.bufferAddr = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(scratch));\n        address.logicPos = static_cast<uint8_t>(AscendC::TPosition::VECCALC);\n        batch_buffer_.SetAddr(address);\n        const auto status = comm_.Init(scratch, kDispatchWriteWorkspaceBytes);'),
        ('        auto status = comm_.write_nbi<true, PIPE_S, PIPE_MTE3, kWindowDataConfig>(\n            channel, reinterpret_cast<__gm__ uint8_t*>(remote.addr + payload_dst_offset), sources, 3);\n        if (status == 0)\n            status = post_window_write<kWindowReadyConfig>(channel, remote.addr + ready_dst_offset, ready_src, sizeof(uint64_t));',
         '        auto batch = comm_.MakeBatchHandle(channel, batch_buffer_, kDispatchWriteWorkspaceBytes);\n        auto status = comm_.WriteNbi<kWindowDataConfig>(\n            batch, reinterpret_cast<__gm__ uint8_t*>(remote.addr + payload_dst_offset), sources, 3);\n        if (status == 0)\n            status = comm_.WriteNbi<kWindowReadyConfig>(batch,\n                reinterpret_cast<__gm__ uint8_t*>(remote.addr + ready_dst_offset),\n                reinterpret_cast<__gm__ uint8_t*>(const_cast<__gm__ uint64_t*>(ready_src)), uint32_t{sizeof(uint64_t)});\n        if (status == 0)\n            status = comm_.BatchCommit(batch);')]
    for before,after in changes:
        assert source.count(before)==1,before
        source=source.replace(before,after)
    return source


def main():
    include=Path('/run/pr3-ep32-build/venv/lib/python3.12/site-packages/deep_gemm/include')
    header=include/'deep_gemm/ep64_dispatch/token_writer.hpp'
    original=header.read_text();assert hashlib.sha256(original.encode()).hexdigest()==EXPECTED_HEADER_SHA
    cann=Path(os.environ['ASCEND_HOME_PATH'])
    assert '9.2.1' in str(cann.resolve()),'selected target CANN changed'
    compiler=cann/'bin/bisheng';adv=cann/'aarch64-linux/asc/include/adv_api'
    assert compiler.is_file() and adv.is_dir()
    # 复用已验证容器的专属可写结果挂载；这里只保存诊断副本，不部署或覆盖仓库。
    root=Path('/run/pr3-out')/('pr3-native64-urma-compile-20261213-'+uuid.uuid4().hex[:10])
    root.mkdir(parents=True);(root/'tmp').mkdir()
    env=os.environ.copy();env.update(TMPDIR=str(root/'tmp'),XDG_CACHE_HOME=str(root/'cache'))
    fixed=root/'include/deep_gemm/ep64_dispatch/token_writer.hpp';fixed.parent.mkdir(parents=True)
    fixed.write_text(patch_writer(original))
    log=Path('/run/pr3-out')/RUN_ID/'worker.log'
    assert log.stat().st_size<4*1024*1024
    lines=log.read_text(errors='replace').splitlines()
    errors=[safe(line.strip()) for line in lines if ': error:' in line or 'error: ' in line or 'private member' in line]
    api=[]
    for directory in (adv/'hcomm',cann/'include/ascendc/hcomm',cann/'include/hcomm'):
        if not directory.is_dir():continue
        for file in sorted(directory.rglob('*.h')):
            if len(api)>=8:break
            data=file.read_text(errors='replace')
            snippets=[dict(line=i+1,text=safe(line.strip())) for i,line in enumerate(data.splitlines())
                if any(symbol in line for symbol in ('MakeBatchHandle(', 'BatchCommit(', 'WriteNbi(', 'write_nbi('))]
            if snippets:api.append(dict(path=str(file),sha256=hashlib.sha256(file.read_bytes()).hexdigest(),signatures=snippets[:8]))
    versions=subprocess.run([str(compiler),'--version'],capture_output=True,text=True,timeout=15)
    flags=['-O2','--npu-arch=dav-3510','--cce-aicore-only','-mllvm','-enable-hiipu-vf-loop-unroll',
           '-mllvm','-cce-aicore-dcpreload-args=false','-std=c++17']
    results=[]
    def compile_case(name,source,patched,seconds=120):
        folder=root/name;folder.mkdir();p=folder/'kernel.asc';p.write_text(source)
        inc=([str(root/'include')] if patched else [])+[str(include),str(adv)]
        command=[str(compiler),*flags,*['-I'+v for v in inc],str(p),'-o',str(folder/'kernel.rel.o')]
        start=time.monotonic()
        with (folder/'stdout.log').open('wb') as stdout,(folder/'stderr.log').open('wb') as stderr:
            child=subprocess.Popen(command,cwd=folder,env=env,stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,start_new_session=True)
            try:code=child.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid,signal.SIGTERM)
                try:child.wait(timeout=5)
                except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait(timeout=3)
                code=124
        failures=[safe(l) for l in (folder/'stderr.log').read_text(errors='replace').splitlines() if 'error:' in l or 'Error' in l]
        row=dict(name=name,exit_code=code,elapsed_seconds=round(time.monotonic()-start,3),
            errors=failures[:8],source_sha256=hashlib.sha256(source.encode()).hexdigest(),patched=patched,
            object_exists=(folder/'kernel.rel.o').is_file())
        results.append(row);return row
    probe='#include <deep_gemm/ascend.hpp>\n#include <deep_gemm/ep64_dispatch/token_writer.hpp>\nextern "C" __global__ __aicore__ void writer_compile_probe() {}\n'
    baseline=compile_case('baseline-header',probe,False)
    candidate=compile_case('public-batch-header',probe,True)
    matching=[]
    cache=Path('/run/pr3-out/pod2-perf-jit/718e93f0fdfb/mte')
    if cache.is_dir():
        for index,p in enumerate(cache.rglob('kernel.asc')):
            assert index<1000,'bounded target cache scan exceeded'
            if p.stat().st_size>128*1024:continue
            text=p.read_text(errors='replace')
            if ('DEEP_GEMM_DISPATCH_TILEXR' not in text and 'ep64_dispatch/mega_moe.hpp' in text
                and re.search(r'mega_moe_impl<64,\s*384,\s*1,\s*32,',text)):
                matching.append((str(p),text))
    full=None
    if candidate['exit_code']==0 and matching:
        # 编译已保存的同一64p/BS32/T0原生JIT源码；只替换writer include，不加载ELF。
        full=compile_case('public-batch-native64-bs32',matching[0][1],True,180)
    assert hashlib.sha256(header.read_text().encode()).hexdigest()==EXPECTED_HEADER_SHA,'installed package changed'
    report=dict(status='PASS',compilation_validation='PASS' if baseline['exit_code']!=0 and candidate['exit_code']==0 and full and full['exit_code']==0 else 'NOT_CONFIRMED',
        purpose='CPU diagnostic collected only; inspect compilation_validation; no workload PASS',npu_workloads_started=False,installed_files_unchanged=True,
        root=str(root),cann=str(cann),compiler_version=versions.stdout.splitlines()[:2],original_header_sha256=EXPECTED_HEADER_SHA,
        proposed_header_sha256=hashlib.sha256(fixed.read_bytes()).hexdigest(),historical_compiler_errors=errors[:12],
        public_api_evidence=api,compile_results=results,matching_saved_native_jit_sources=len(matching),
        patch_origin='DeepGEMM PR6 da6124c43e869e2121e35b74cfe09d11c2a605f5 public Hcomm batch API migration',
        limitation='CPU compilation does not prove runtime correctness, cleanup, performance or actual port widths')
    (root/'compile-proof.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
