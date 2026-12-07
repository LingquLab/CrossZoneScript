#!/usr/bin/env python3
"""读取修正预编译顺序后的首个失败节点，回传短摘要而不重跑测试。"""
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
    assert options in ({'segment': 'collective-candidate-1'}, {'segment': 'deadline-candidate-1'})
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    source = r'''import json,os,pathlib,re,sys
name=sys.argv[1]
assert name in ('collective-candidate-1','deadline-candidate-1')
namespace='sentinel-deadline' if name=='deadline-candidate-1' else 'sentinel-collective'
root=pathlib.Path('/deepep-test/megamoe-ep64-results/codex-ceab9981-'+namespace)
segment=root/('segment-prepare_run-'+name)
active=json.loads((segment/'active-case.json').read_text());case=pathlib.Path(active['folder'])
assert case.parent==root
controller=(case/'controller.log').read_text(errors='replace')
report={'read_only':True,'tests_started_by_inspection':False,'active':active['case']}
saved=segment/'result.json'
if saved.is_file():
 result=json.loads(saved.read_text())
 report['segment_result']={key:result.get(key) for key in ('status','error_type','reason')}
 report['exception_tail']=[line[:220] for line in result.get('exception_tail',[])[-3:]]
report['controller_tail']=[line[:230] for line in controller.splitlines()[-3:]]
matches=re.findall(r'node (\d+) \([^\n]*?\) exited',controller)
node=int(matches[-1]) if matches else 0
outputs=[p for p in case.glob('megamoe_ep64_timer*') if p.is_dir()]
report['first_failed_node']=node
report['failed_node_explicit']=bool(matches)
report['outputs']=len(outputs)
report['rank_profiles']=sum(len(list(p.glob('node*/case*/rank*_msprof.csv'))) for p in outputs)
if outputs:
 nodes=[]
 for idx in range(8):
  path=outputs[-1]/f'node{idx:02d}.log'
  if not path.is_file():nodes.append([idx,'missing']);continue
  text=path.read_text(errors='replace')
  errors=re.findall(r'^.*(?:RuntimeError:|AssertionError:|Error:| error:|ERR[0-9]|EI[0-9]).*$',text,re.M)
  nodes.append([idx,path.stat().st_size,len(errors)])
  if errors and 'first_node_error' not in report:report['first_node_error']=errors[0][:520]
 report['nodes']=nodes
 log=outputs[-1]/f'node{node:02d}.log'
 lines=log.read_text(errors='replace').splitlines() if log.is_file() else []
 errors=[line[:520] for line in lines if re.search(r'RuntimeError:|AssertionError:|Error:| error:|\[Error\]|ERR[0-9]|EI[0-9]',line)]
 report['node_errors']=errors[-3:]
 frames=[]
 for line in lines:
  m=re.search(r'File "([^"]+)", line (\d+)',line)
  if m:frames.append(pathlib.Path(m.group(1)).name+':'+m.group(2))
 report['node_frames']=frames[-6:]
 report['node_log_bytes']=log.stat().st_size if log.is_file() else 0
report['completed_rows']=len(list(root.glob('*-'+name+'/verified.json')))
report['live_controllers']=0
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal() or int(p.name)==os.getpid():continue
 try:
  if os.readlink(p/'cwd')==str(case) and (p/'comm').read_text().strip().startswith('python'):report['live_controllers']+=1
 except OSError:pass
text=json.dumps(report,separators=(',',':'))
if len(text.encode())>=1700:
 for key in ('controller_tail','node_frames','node_errors','node_log_bytes'):report.pop(key,None)
 text=json.dumps(report,separators=(',',':'))
assert len(text.encode())<1800
print(text)
'''
    clients = {}
    try:
        client = connect_hosts(clients, (0,))[0]
        stdin, out, err = client.exec_command(shlex.join([
            'timeout', '-k', '3', '30', 'docker', 'exec', 'deepep_test', '/usr/bin/python3', '-c', source,
            options['segment']]), timeout=40)
        stdin.close()
        raw, errors = out.read(1801), err.read(2049)
        assert out.channel.recv_exit_status() == 0 and not errors and len(raw) <= 1800
        print(json.dumps(json.loads(raw), separators=(',', ':')), flush=True)
    finally:
        for client in clients.values():
            client.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'inspection': 'FAIL', 'error_type': type(exc).__name__, 'tests_started': False}))
        raise SystemExit(2)
