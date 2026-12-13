"""承接第3轮证据，在57号容器CPU编译真实64p/BS32融合实例；无NPU。"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import shlex
import sys

from run_queued64_full import BASE_SHA


def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；先核对第3轮原接口编译失败与空probe链接错误，只编译实际融合kernel的公开批次API及CQ退休候选；不重跑已完成header探针、不加载ELF、不启动NPU或改安装包')
 args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
 output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
 prior=json.loads((runs/'pr3-green64-native-urma-compile-probe-20261213/3/execution/native64-compile-proof.json').read_text(encoding='utf-8'))
 assert prior['status']=='PASS' and prior['compilation_validation']=='NOT_CONFIRMED' and prior['npu_workloads_started'] is False
 assert prior['root']=='/run/pr3-out/pr3-native64-urma-compile-20261213-44e8c17c1b'
 base=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
 assert hashlib.sha256(base.encode()).hexdigest()==BASE_SHA
 payload=next(ast.literal_eval(n.value) for n in ast.parse(base).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
 inner=Path(__file__).with_name('compile_native64_full_remote.py').read_text(encoding='utf-8')
 shell='set -e\nsource /opt/pr3/runtime.env.sh\n'+shlex.join(['/usr/local/python3.12.16/bin/python3','-B','-c',inner])
 outer="""import json,re,subprocess,types,uuid
from pathlib import Path
helpers=types.ModuleType('runtime');exec(compile(COMMON,'verified-common','exec'),helpers.__dict__)
helpers.HOST='7.248.102.57';helpers.IMAGE_INFO=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/images/rootfs-verified32.json')
execute,image=helpers.runtime();assert image=='sha256:6894d9e1a4ddcaf28a062520d74e289a8d85d0aebf0f5d76ed5431418b754b2e'
capture=Path('/run/deepep-tilexr-pr3/out')/('native64-full-compile-capture-'+uuid.uuid4().hex[:10]);capture.mkdir()
r=subprocess.run(execute+['/bin/bash','--noprofile','--norc','-c',SHELL],stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=420)
(capture/'inner.stdout').write_text(r.stdout);(capture/'inner.stderr').write_text(r.stderr)
if r.returncode==0:report=json.loads(r.stdout)
else:
 lines=[]
 for line in r.stderr.splitlines():
  if re.search(r'(?i)password|secret|bearer|authorization|api[_-]?key|access[_-]?token',line):line='[sensitive line omitted]'
  if any(s in line for s in ('Error','Traceback','File ','assert ')):lines.append(line[:600])
 report=dict(status='PASS',purpose='CPU diagnostics only; inner failure',compilation_validation='NOT_CONFIRMED',npu_workloads_started=False,inner_exit_code=r.returncode,errors=lines[-8:])
report['capture_directory']=str(capture)
print(json.dumps(report),flush=True)
"""
 sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
 import direct_ssh
 from direct_ssh import DirectSSH
 from session_ssh import HELPER
 from deploy_four_direct import remote_script
 direct_ssh.PORTS['7.248.102.57']=22
 prelude='COMMON='+repr(payload['common'])+'\nSHELL='+repr(shell)+'\n'
 with DirectSSH(output/'full-compile-logs',HELPER) as ssh:report=ssh.run('7.248.102.57',remote_script(outer,prelude),'native64-full-compile',timeout=450)
 (output/'native64-full-compile-proof.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
 print(json.dumps(report),flush=True)
 assert report.get('status')=='PASS' and report.get('npu_workloads_started') is False


if __name__=='__main__':main()
