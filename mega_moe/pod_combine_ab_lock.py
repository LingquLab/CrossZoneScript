#!/usr/bin/env python3
"""只读核对部署启动器的运行锁和持有进程，不释放锁或结束任务。"""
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
    assert json.loads(parser.parse_args().args_file.read_text()) == {'inspect': 'deployment_run_lock'}
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    logging.disable(logging.CRITICAL)
    inner = r'''import ast,json,os,pathlib,subprocess
p=pathlib.Path('/opt/deepgemm-ep64/etc/run.lock')
s=pathlib.Path('/opt/deepgemm-ep64/bin/python3').read_text()
tree=ast.parse(s); lines=s.splitlines(); sites=[]
for node in ast.walk(tree):
 if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr=='flock':
  sites.append({'line':node.lineno,'call':ast.unparse(node),'context':lines[max(0,node.lineno-3):node.lineno+3]})
stat=p.stat()
key=f'{os.major(stat.st_dev):02x}:{os.minor(stat.st_dev):02x}:{stat.st_ino}'
matches=[]
for line in pathlib.Path('/proc/locks').read_text().splitlines():
 parts=line.split()
 if key not in parts: continue
 pos=parts.index(key); pid=int(parts[pos-1]); item={'pid':pid,'kind':parts[1],'mode':parts[pos-2]}
 if pid>0:
  base=pathlib.Path('/proc')/str(pid)
  try:
   item['cwd']=os.readlink(base/'cwd');item['comm']=(base/'comm').read_text().strip()
   argv=(base/'cmdline').read_bytes().decode(errors='replace').split('\0')
   item['python_or_shell_scripts']=[pathlib.Path(a).name for a in argv if a.endswith(('.py','.sh'))][:4]
   state=subprocess.run(['ps','-p',str(pid),'-o','etime=,stat='],capture_output=True,text=True,timeout=3)
   item['elapsed_and_state']=state.stdout.strip()[:80]
  except (OSError,ProcessLookupError): item['process_disappeared']=True
 matches.append(item)
print(json.dumps({'lock_key':key,'lock_matches':matches,'flock_sites':sites,'read_only':True,'npu_work_started':False}))
'''
    outer = r'''import json,pathlib,subprocess,sys
p=subprocess.run(['docker','exec','deepep_test','/usr/bin/python3','-c',sys.argv[1]],capture_output=True,text=True,timeout=15)
assert p.returncode==0 and not p.stderr
report=json.loads(p.stdout); key=report['lock_key']; host=[]
for line in pathlib.Path('/proc/locks').read_text().splitlines():
 parts=line.split()
 if key not in parts: continue
 pos=parts.index(key); pid=int(parts[pos-1]); item={'host_pid':pid,'kind':parts[1],'mode':parts[pos-2]}
 try:
  proc=pathlib.Path('/proc')/str(pid)
  item['comm']=(proc/'comm').read_text().strip()
  item['cwd']=str(proc.joinpath('cwd').resolve())
  status=subprocess.run(['ps','-p',str(pid),'-o','etime=,stat='],capture_output=True,text=True,timeout=3)
  item['elapsed_and_state']=status.stdout.strip()[:80]
 except OSError: item['process_disappeared']=True
 host.append(item)
report['host_lock_matches']=host
print(json.dumps(report))
'''
    clients = {}
    try:
        client = connect_hosts(clients, (0,))[0]
        stdin, out, err = client.exec_command(shlex.join(['python3', '-c', outer, inner]), timeout=30)
        stdin.close()
        raw, errors = out.read(12001), err.read(4097)
        assert out.channel.recv_exit_status() == 0 and not errors and len(raw) <= 12000
        print(json.dumps(json.loads(raw)), flush=True)
    finally:
        for client in clients.values():
            client.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'status': 'FAIL', 'error_type': type(exc).__name__,
                          'read_only': True, 'npu_work_started': False}))
        raise SystemExit(2)
