"""Compile the actual URMA Dispatch / MTE Combine specialization without NPU work."""
import json,shlex
from control_common import Control,ROOT

GUEST=r'''
import hashlib,json,subprocess,sys
from pathlib import Path
r=Path(ROOT_PATH);build=r/'build/dispatch-mte-combine';build.mkdir(exist_ok=False)
identity=json.loads((r/'build/result.json').read_text());assert identity['commit']=='7e4da1ac9e94d52dea6f2a0a3b2126b8924b3ea0'
original=(r/'build/dispatch-urma/kernel.asc').read_text()
assert original.count('#define DEEP_GEMM_COMBINE_TILEXR 1')==1
source=build/'kernel.asc';source.write_text(original.replace('#define DEEP_GEMM_COMBINE_TILEXR 1','#define DEEP_GEMM_COMBINE_TILEXR 0'))
cann=Path('/usr/local/Ascend/cann-9.2.1');old=Path('/tmp/codex-pr3-fw1-d7a9c0e-ep64-bs256-t1-20261216')
commands=[('compile',[str(cann/'bin/bisheng'),'-O2','--npu-arch=dav-3510','--cce-aicore-only','-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false','--cce-disable-vf-stack-reserved-ubuf','-std=c++17','-I'+str(r/'candidate/deep_gemm/include'),'-I'+str(old/'TileXR/include'),'-I'+str(cann/'aarch64-linux/asc/include/adv_api'),str(source),'-o',str(build/'kernel.rel.o')]),
 ('link',[str(cann/'bin/ld.lld'),'-m','aicorelinux','-Ttext','0','--no-mmap-output-file',str(build/'kernel.rel.o'),'-o',str(build/'kernel.o')])]
for phase,command in commands:
 p=subprocess.run(command,capture_output=True,timeout=360)
 (build/(phase+'.stdout')).write_bytes(p.stdout);(build/(phase+'.stderr')).write_bytes(p.stderr)
 if p.returncode:
  errors=[s[:700] for s in p.stderr.decode(errors='replace').splitlines() if 'error:' in s or 'static_assert' in s][:6]
  result=dict(status='FAIL',phase=phase,exit=p.returncode,errors=errors,npu_workload_started=False)
  (build/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result));sys.exit(1)
raw=(build/'kernel.o').read_bytes();assert raw.startswith(b'\x7fELF')
result=dict(status='PASS',scope='URMA Dispatch with MTE Combine offline compile/link only',commit=identity['commit'],bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),npu_workload_started=False)
(build/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''.replace('ROOT_PATH',repr(ROOT))

def main():
 control=Control()
 command=shlex.join(['runc','--root','/run/pr3-portable-state','exec','deepep-tilexr-pr3','bash','-c','source "$1";shift;exec "$@"','offline-only','/tmp/codex-pr3-fw1-d7a9c0e-ep64-bs256-t1-20261216/env.sh','/opt/pr3/venv/bin/python3','-c',GUEST])
 row=control.call('ep64-63',command,label='offline-mte-combine',timeout=450)
 print(json.dumps(row.get('result') or dict(status='FAIL',exit=row['ssh_exit'],errors=row.get('error_tail'))),flush=True)
 assert row['ssh_exit']==0 and row.get('result') and row['result']['status']=='PASS','Offline specialization failed; inspect saved compile errors'

if __name__=='__main__':main()
