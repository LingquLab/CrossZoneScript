"""CPU编译固定64p/BS32融合kernel的两种候选；不运行kernel，不替换安装包。"""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time
import uuid

from_source=Path('/run/pr3-out/pr3-native64-urma-compile-20261213-44e8c17c1b')
proof=json.loads((from_source/'compile-proof.json').read_text())
assert proof['original_header_sha256']=='e909ceeab84d8bb5c6c9b994ff642d877aecf58e63ec627233b82b522292722f'
assert proof['proposed_header_sha256']=='fc2490ae5bdbcaa2e5404882ac51729dcd8bf7d705e6911c3c0640c44930a57e'
assert proof['compile_results'][0]['exit_code']!=0
assert any('write_nbi' in e for e in proof['compile_results'][0]['errors'])
assert proof['compile_results'][1]['exit_code']!=0
assert any('auto derivate failed' in e for e in proof['compile_results'][1]['errors'])
include=Path('/run/pr3-ep32-build/venv/lib/python3.12/site-packages/deep_gemm/include')
relative=Path('deep_gemm/ep64_dispatch/token_writer.hpp')
assert hashlib.sha256((include/relative).read_bytes()).hexdigest()==proof['original_header_sha256']
patched=(from_source/'include'/relative).read_text()
assert hashlib.sha256(patched.encode()).hexdigest()==proof['proposed_header_sha256']
retired=' and entity->sqHead == entity->sqTail'
assert patched.count(retired)==1
variants=[('public-batch',patched),('public-batch-cq-retired',patched.replace(retired,''))]
layout=(include/'deep_gemm/ep64_dispatch/layout.hpp').read_text()
assert 'BLOCK_M = 256' in layout and 'kNumCompletionMBlocks = 16' in layout
assert 'kNumFastSrcSlotsPerExpert = kNumCompletionMBlocks * BLOCK_M' in layout
assert 'dispatch_urma_write_batched(dispatch_urma_write_batched or dispatch_urma_write_peer_owner)' in layout
# Registered base1024 is primed before BS32 views; max progress remains that of the base.
progress=(1024+255)//256+max((64*1024*6+255)//256,(64*1024*6+127)//128)+384//64
assert progress==3082
source='''#include <deep_gemm/ep64_dispatch/mega_moe.hpp>
static void __instantiate() {
 auto p = reinterpret_cast<void*>(&deep_gemm::ep64_dispatch::mega_moe_impl<64,384,1,32,6,5120,2304,true,3082,bfloat16_t,false,true,true,2,true,false,false,false,true,true,true,true,true,true,true>);
}
'''
cann=Path(os.environ['ASCEND_HOME_PATH']);assert '9.2.1' in str(cann.resolve())
compiler=cann/'bin/bisheng';adv=cann/'aarch64-linux/asc/include/adv_api'
root=Path('/run/pr3-out')/('pr3-native64-full-compile-20261213-'+uuid.uuid4().hex[:10]);root.mkdir()
(root/'tmp').mkdir();env=os.environ.copy();env.update(TMPDIR=str(root/'tmp'),XDG_CACHE_HOME=str(root/'cache'))
flags=['-O2','--npu-arch=dav-3510','--cce-aicore-only','-mllvm','-enable-hiipu-vf-loop-unroll',
 '-mllvm','-cce-aicore-dcpreload-args=false','--cce-disable-vf-stack-reserved-ubuf','-std=c++17']
results=[]
for name,header in variants:
 folder=root/name;folder.mkdir();private=folder/'include'/relative;private.parent.mkdir(parents=True);private.write_text(header)
 code=folder/'kernel.asc';code.write_text(source)
 command=[str(compiler),*flags,'-I'+str(folder/'include'),'-I'+str(include),'-I'+str(adv),str(code),'-o',str(folder/'kernel.o')]
 start=time.monotonic()
 with (folder/'stdout.log').open('wb') as stdout,(folder/'stderr.log').open('wb') as stderr:
  child=subprocess.Popen(command,cwd=folder,env=env,stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,start_new_session=True)
  try:rc=child.wait(timeout=180)
  except subprocess.TimeoutExpired:
   os.killpg(child.pid,signal.SIGTERM)
   try:child.wait(timeout=5)
   except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait(timeout=3)
   rc=124
 errors=[line[:700] for line in (folder/'stderr.log').read_text(errors='replace').splitlines() if 'error:' in line][:8]
 binary=folder/'kernel.o'
 results.append(dict(name=name,exit_code=rc,elapsed_seconds=round(time.monotonic()-start,3),errors=errors,
  header_sha256=hashlib.sha256(header.encode()).hexdigest(),binary_bytes=binary.stat().st_size if binary.is_file() else 0))
assert hashlib.sha256((include/relative).read_bytes()).hexdigest()==proof['original_header_sha256']
report=dict(status='PASS',purpose='CPU full-kernel compile diagnostic only; no workload PASS',
 compilation_validation='PASS' if all(r['exit_code']==0 and r['binary_bytes']>0 for r in results) else 'NOT_CONFIRMED',
 npu_workloads_started=False,installed_files_unchanged=True,root=str(root),cann=str(cann),results=results,
 source_origin='Reconstructed from pinned718 get_dispatch_workspace and1024 baseprime, not recovered cached JIT',
 configuration=dict(world_size=64,bs=32,allocation_capacity=1024,max_progress_blocks=progress,timer=0,
  low_latency=True,dispatch='native-hcomm-urma-write',combine='mte',peer_owner=True,merged_payload=True),
 source_sha256=hashlib.sha256(source.encode()).hexdigest(),
 scratch_review='peer_owner is already promoted to batched in Workspace; existing comm_workspace_end reserves512bytes. No extra scratch patch applied.',
 limitation='Compilation is not hardware correctness/cleanup/performance or actual port-width verification')
(root/'full-compile-proof.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report),flush=True)
