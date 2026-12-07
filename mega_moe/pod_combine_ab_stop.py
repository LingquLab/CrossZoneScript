#!/usr/bin/env python3
"""取消后清理本段远端控制进程，防止 SSH 断开后等待器继续启动；不操作其他任务。"""
import argparse
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_ep64_mte_read import connect_hosts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    assert options in ({'segment': 'candidate-first-1'},
                       {'study': 'sentinel-collective', 'segment': 'collective-candidate-1'},
                       {'study': 'sentinel-deadline', 'segment': 'deadline-remaining-2'})
    namespace = {'sentinel-collective': 'sentinel-collective',
                 'sentinel-deadline': 'sentinel-deadline'}.get(options.get('study'), 'combine-ab')
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    logging.disable(logging.CRITICAL)
    source = r'''import json,os,pathlib,signal,time
root=pathlib.Path('/deepep-test/megamoe-ep64-results')/('codex-ceab9981-'+NAMESPACE)
segment=SEGMENT
logs=root/('segment-run-'+segment)
if not logs.is_dir():logs=root/('segment-prepare_run-'+segment)
assert logs.is_dir(),'SEGMENT_NOT_FOUND'
active=logs/'active-case.json'
folder=pathlib.Path(json.loads(active.read_text())['folder']) if active.is_file() else root/('candidate-timer0-bs32-'+segment)
assert folder.parent==root and folder.name.endswith('-'+segment)
def processes():
 controllers=[]; runners=[]
 for p in pathlib.Path('/proc').iterdir():
  if not p.name.isdecimal() or int(p.name)==os.getpid():continue
  try:
   if (p/'stat').read_text().split(') ',1)[1].startswith('Z'):continue
   if not (p/'comm').read_text().strip().startswith('python'):continue
   pid=int(p.name); cwd=os.readlink(p/'cwd')
   location=pathlib.Path(cwd)
   if location.parent==root and location.name.endswith('-'+segment):controllers.append(pid);continue
   argv=(p/'cmdline').read_bytes().decode(errors='replace').split('\0')
   for arg in argv:
    if not arg.startswith('{'):continue
    try: value=json.loads(arg)
    except ValueError:continue
    if isinstance(value,dict) and value.get('segment')==segment and value.get('action')=='run':
     runners.append(pid);break
  except (OSError,ProcessLookupError):pass
 return controllers,runners
controllers,runners=processes()
# 先冻结本段编排进程，防止检查与退出之间又启动下一个 BS。
for pid in runners:
 try:os.kill(pid,signal.SIGSTOP)
 except ProcessLookupError:pass
controllers,_=processes()
# 先让原启动器执行 SIGTERM/finally 清理；仅信号本段唯一目录中的 Python 控制进程。
for pid in controllers:
 try:os.kill(pid,signal.SIGTERM)
 except ProcessLookupError:pass
deadline=time.monotonic()+35
while time.monotonic()<deadline:
 current,_=processes()
 if not current:break
 time.sleep(.2)
current,remaining_runners=processes()
for pid in remaining_runners:
 try:
  os.kill(pid,signal.SIGTERM)
  os.kill(pid,signal.SIGCONT)
 except ProcessLookupError:pass
for _ in range(25):
 current,remaining_runners=processes()
 if not current and not remaining_runners:break
 time.sleep(.2)
outputs=list(root.glob('*-'+segment+'/megamoe_ep64_timer*'))
report={'segment':segment,'cancelled_controller_count':len(controllers),
        'cancelled_orchestrator_count':len(runners),'remaining_controller_count':len(current),
        'remaining_orchestrator_count':len(remaining_runners),'worker_output_created':bool(outputs),
        'tests_launched_by_cleanup':False,'other_workloads_touched':False}
(logs/'stop-receipt.json').write_text(json.dumps(report))
print(json.dumps(report))
assert not current and not remaining_runners,'OWNED_CONTROLLER_STILL_RUNNING'
'''
    source = 'NAMESPACE=' + repr(namespace) + '\nSEGMENT=' + repr(options['segment']) + '\n' + source
    clients = {}
    try:
        client = connect_hosts(clients, (0,))[0]
        stdin, out, err = client.exec_command(shlex.join([
            'timeout', '-k', '3', '55', 'docker', 'exec', 'deepep_test', '/usr/bin/python3', '-c', source]), timeout=65)
        stdin.close()
        raw, errors = out.read(4097), err.read(4097)
        assert out.channel.recv_exit_status() == 0 and not errors and len(raw) <= 4096
        print(json.dumps(json.loads(raw)), flush=True)
    finally:
        for client in clients.values():
            client.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'status': 'FAIL', 'error_type': type(exc).__name__,
                          'tests_launched_by_cleanup': False}))
        raise SystemExit(2)
