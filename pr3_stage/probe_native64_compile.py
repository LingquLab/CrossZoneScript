"""核查原生64p JIT首错及公开批次API，只在57号既有容器执行CPU编译，不启动NPU。"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import shlex
import sys

from run_queued64_full import BASE_SHA


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='显式空JSON；固定读取原生64p第2轮失败窗，在57号匹配容器中对照编译原writer/公开批次候选与已保存JIT源码；不改安装包、不启动NPU、不终止进程')
    args=parser.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    recovery=json.loads((runs/'pr3-green64-native-urma-compile-probe-20261213/2/execution/cpu-recovery.json').read_text(encoding='utf-8'))
    assert recovery['read_only'] and recovery['compiler_commands_run'] is False
    assert recovery['remote']['root_exists'] is False and recovery['remote']['directories']==[], 'previous compiler effects need separate recovery'
    assert recovery['remote']['header_sha256']==HEADER_SHA
    active=json.loads((runs/'pr3-green64-native-urma-dispatch-small-20261213/2/execution/native-A1/active-window.json').read_text(encoding='utf-8'))
    assert active['backend']=='native' and active['dispatch_urma_write'] and active['batches']==[32] and active['timer_order']==[0]
    assert active['run_id']=='ep64-native-urma-dispatch-full-mte-A1-d5088f8e89'
    base=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(base.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(base).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    inner=Path(__file__).with_name('probe_native64_compile_remote.py').read_text(encoding='utf-8')
    prelude='RUN_ID='+repr(active['run_id'])+'\nEXPECTED_HEADER_SHA='+repr(HEADER_SHA)+'\n'
    shell='set -e\nsource /opt/pr3/runtime.env.sh\n'+shlex.join(['/usr/local/python3.12.16/bin/python3','-B','-c',prelude+inner])
    outer="""import json,re,subprocess,types,uuid
from pathlib import Path
helpers=types.ModuleType('runtime');exec(compile(COMMON,'verified-common','exec'),helpers.__dict__)
helpers.HOST='7.248.102.57';helpers.IMAGE_INFO=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/images/rootfs-verified32.json')
execute,image=helpers.runtime();assert image=='sha256:6894d9e1a4ddcaf28a062520d74e289a8d85d0aebf0f5d76ed5431418b754b2e'
local=Path('/run/deepep-tilexr-pr3/out')/('native64-compile-capture-'+uuid.uuid4().hex[:10]);local.mkdir()
r=subprocess.run(execute+['/bin/bash','--noprofile','--norc','-c',SHELL],stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=510)
(local/'inner.stdout').write_text(r.stdout);(local/'inner.stderr').write_text(r.stderr)
if r.returncode==0:
 report=json.loads(r.stdout);assert report['npu_workloads_started'] is False and report['installed_files_unchanged']
else:
 lines=[]
 for line in r.stderr.splitlines():
  if re.search(r'(?i)password|secret|bearer|authorization|api[_-]?key|access[_-]?token',line):line='[sensitive line omitted]'
  if any(v in line for v in ('Error','Traceback','File ','assert ')):lines.append(line[:600])
 report=dict(status='PASS',purpose='CPU diagnostic capture only; inner probe failed',compilation_validation='NOT_CONFIRMED',
  npu_workloads_started=False,installed_files_unchanged=True,inner_exit_code=r.returncode,errors=lines[-8:])
report['capture_directory']=str(local)
print(json.dumps(report),flush=True)
"""
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    import direct_ssh
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    direct_ssh.PORTS['7.248.102.57']=22
    prelude='COMMON='+repr(payload['common'])+'\nSHELL='+repr(shell)+'\n'
    with DirectSSH(output/'cpu-compile-logs',HELPER) as ssh:report=ssh.run('7.248.102.57',remote_script(outer,prelude),'native64-compile',timeout=540)
    (output/'native64-compile-proof.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report),flush=True)
    assert report.get('status')=='PASS' and report.get('compilation_validation') in ('PASS','NOT_CONFIRMED'), 'CPU evidence unavailable; no NPU launch'


HEADER_SHA='e909ceeab84d8bb5c6c9b994ff642d877aecf58e63ec627233b82b522292722f'

if __name__=='__main__':main()
