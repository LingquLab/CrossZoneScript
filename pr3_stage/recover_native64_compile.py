"""仅读取上轮CPU探针保存报告和专属编译目录；不重跑编译，不启动NPU。"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import shlex
import sys

from run_queued64_full import BASE_SHA
from inspect_failed_window_remote import safe


INNER=r'''
import hashlib,json,os,re
from pathlib import Path
def safe(s):
 if re.search(r'(?i)password|secret|bearer|authorization|api[_-]?key|access[_-]?token',str(s)):return '[sensitive line omitted]'
 return ''.join(c for c in str(s) if c.isprintable())[:700]
header=Path('/run/pr3-ep32-build/venv/lib/python3.12/site-packages/deep_gemm/include/deep_gemm/ep64_dispatch/token_writer.hpp')
cann=Path(os.environ.get('ASCEND_HOME_PATH','/nonexistent'))
root=Path('/home/c00996840/ai/DeepGEMM-Ascend')
report=dict(read_only=True,npu_workloads_started=False,compiler_commands_run=False,
 header_sha256=hashlib.sha256(header.read_bytes()).hexdigest() if header.is_file() else None,
 selected_cann=str(cann),resolved_cann=str(cann.resolve()),compiler_exists=(cann/'bin/bisheng').is_file(),
 adv_api_exists=(cann/'aarch64-linux/asc/include/adv_api').is_dir(),root_exists=root.is_dir(),directories=[])
if root.is_dir():
 dirs=sorted(root.glob('pr3-native64-urma-compile-20261213-*'),key=lambda p:p.stat().st_mtime)
 assert len(dirs)<=20,'bounded CPU directory inventory exceeded'
 for folder in dirs[-5:]:
  row=dict(path=str(folder),files=[p.name for p in folder.iterdir()],compiles=[])
  proof=folder/'compile-proof.json'
  if proof.is_file() and proof.stat().st_size<50000:row['compile_proof']=json.loads(proof.read_text())
  for name in ('baseline-header','public-batch-header','public-batch-native64-bs32'):
   p=folder/name
   if not p.is_dir():continue
   entry=dict(name=name,object_exists=(p/'kernel.rel.o').is_file())
   f=p/'stderr.log'
   if f.is_file() and f.stat().st_size<4*1024*1024:
    lines=f.read_text(errors='replace').splitlines()
    entry['errors']=[safe(l) for l in lines if 'error:' in l or 'Error' in l][:12]
    entry['stderr_bytes']=f.stat().st_size
   row['compiles'].append(entry)
  report['directories'].append(row)
log=Path('/run/pr3-out/ep64-native-urma-dispatch-full-mte-A1-d5088f8e89/worker.log')
assert log.stat().st_size<4*1024*1024
lines=log.read_text(errors='replace').splitlines()
report['original_jit_compiler_errors']=[safe(l) for l in lines if 'error:' in l or 'private member' in l][:12]
print(json.dumps(report),flush=True)
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='显式空JSON；固定CPU探针第1轮与57号容器专属目录，仅恢复输出；不编译、不写安装目录、不启动NPU或终止进程')
    args=parser.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    previous=runs/'pr3-green64-native-urma-compile-probe-20261213/1/execution'
    report=json.loads((previous/'native64-compile-proof.json').read_text(encoding='utf-8'))
    saved={k:safe(str(report[k]),1400) for k in ('status','stage','reason','error','compilation_validation') if k in report}
    logs=[]
    for name in ('native64-compile.stdout','native64-compile.stderr'):
        p=previous/'cpu-compile-logs'/name
        if p.is_file() and p.stat().st_size<4*1024*1024:
            lines=p.read_text(encoding='utf-8',errors='replace').splitlines()
            logs.append(dict(name=name,bytes=p.stat().st_size,errors=[safe(l,500) for l in lines if any(s in l for s in ('Error','Traceback','assert ','File '))][:6]))
    base=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(base.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(base).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    shell='set -e\nsource /opt/pr3/runtime.env.sh\n'+shlex.join(['/usr/local/python3.12.16/bin/python3','-B','-c',INNER])
    outer="""import json,subprocess,types
from pathlib import Path
helpers=types.ModuleType('runtime');exec(compile(COMMON,'verified-common','exec'),helpers.__dict__)
helpers.HOST='7.248.102.57';helpers.IMAGE_INFO=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/images/rootfs-verified32.json')
execute,image=helpers.runtime();assert image=='sha256:6894d9e1a4ddcaf28a062520d74e289a8d85d0aebf0f5d76ed5431418b754b2e'
r=subprocess.run(execute+['/bin/bash','--noprofile','--norc','-c',SHELL],stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=45)
assert r.returncode==0,'read-only CPU artifact query unavailable'
print(json.dumps(json.loads(r.stdout)),flush=True)
"""
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    import direct_ssh
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    direct_ssh.PORTS['7.248.102.57']=22
    prelude='COMMON='+repr(payload['common'])+'\nSHELL='+repr(shell)+'\n'
    with DirectSSH(output/'cpu-recovery-logs',HELPER) as ssh:remote=ssh.run('7.248.102.57',remote_script(outer,prelude),'recover-cpu-compile',timeout=75)
    result=dict(status='PASS',purpose='saved CPU evidence recovery only; not workload PASS',read_only=True,
        npu_workloads_started=False,compiler_commands_run=False,saved_result=saved,saved_logs=logs,remote=remote)
    assert remote.get('read_only') is True and remote.get('compiler_commands_run') is False,'recovery incomplete; no compiler rerun'
    (output/'cpu-recovery.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    assert len(json.dumps(result).encode())<50000
    print(json.dumps(result),flush=True)


if __name__=='__main__':main()
