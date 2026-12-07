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
    assert options in ({'segment': 'collective-candidate-1'}, {'segment': 'deadline-candidate-1'},
                       {'segment': 'sync-upper-pilot-1'})
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    source = r'''import json,os,pathlib,re,sys
name=sys.argv[1]
namespace={'collective-candidate-1':'sentinel-collective','deadline-candidate-1':'sentinel-deadline',
 'sync-upper-pilot-1':'sync-upper-bound'}[name]
root=pathlib.Path('/deepep-test/megamoe-ep64-results/codex-ceab9981-'+namespace)
segment=root/('segment-prepare_run-'+name)
if not (segment/'active-case.json').is_file():
 report={'read_only':True,'tests_started_by_inspection':False,'active_case_found':False,'segment_exists':segment.is_dir()}
 report['preparation_files']=[[p.name,p.stat().st_size] for p in sorted(segment.glob('*.log'))][:10]
 package=segment/'candidate-package.log'
 if package.is_file():
  lines=package.read_text(errors='replace').splitlines()
  report['candidate_package_tail']=[line[:260] for line in lines[-4:] if not re.search(r'password|token=|secret',line,re.I)]
 report['wrapper_matches_expected']=__import__('hashlib').sha256(pathlib.Path('/opt/deepgemm-ep64/bin/python3').read_bytes()).hexdigest()=='8826c96354c4583d09231357bae8f21dee6499521ac4e5418b557415ad64aba6'
 report['live_orchestrators']=[]
 report['live_build_processes']=[]
 for process in pathlib.Path('/proc').iterdir():
  if not process.name.isdecimal() or int(process.name)==os.getpid():continue
  try:
   args=(process/'cmdline').read_bytes().decode(errors='replace').split('\0')
   if any('/workspace/codex-ceab9981-sync-upper-bound/' in arg or '/.megamoe-runs/code/.prepare.' in arg for arg in args if arg) and (process/'comm').read_text().strip() not in ('docker','timeout'):
    report['live_build_processes'].append([int(process.name),(process/'comm').read_text().strip()])
   for arg in args:
    if not arg.startswith('{'):continue
    value=json.loads(arg)
    if isinstance(value,dict) and value.get('segment')==name:report['live_orchestrators'].append([int(process.name),(process/'comm').read_text().strip()]);break
  except (OSError,ValueError):pass
 saved=segment/'result.json'
 if saved.is_file():
  result=json.loads(saved.read_text())
  report['segment_result']={key:result.get(key) for key in ('status','error_type','reason')}
  report['exception_tail']=[line[:220] for line in result.get('exception_tail',[])[-3:]]
 report['build_errors']=[]
 for log in sorted(segment.glob('*package.log')):
  errors=[line[:240] for line in log.read_text(errors='replace').splitlines() if re.search(r'error:|Error:|FAILED',line)]
  if errors:report['build_errors'].append({'file':log.name,'errors':errors[:2]})
 text=json.dumps(report,separators=(',',':'))
 if len(text.encode())>=1800:report.pop('preparation_files',None);text=json.dumps(report,separators=(',',':'))
 assert len(text.encode())<1800;print(text);sys.exit(0)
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
report['owned_processes']=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal() or int(p.name)==os.getpid():continue
 try:
  args=(p/'cmdline').read_bytes().decode(errors='replace').split('\0')
  if any(arg==str(case) or arg.startswith(str(case)+'/') or (arg.startswith('{') and json.loads(arg).get('segment')==name) for arg in args if arg):
   report['owned_processes'].append([int(p.name),(p/'comm').read_text().strip()])
 except (OSError,ValueError,AttributeError):pass
if outputs:
 report['csv_rows']=[]
 for idx in range(8):
  paths=list((outputs[-1]/f'node{idx:02d}').glob('case*/rank*_msprof.csv'))
  report['csv_rows'].append([idx,len(paths),sorted(set(len(p.read_text().splitlines())-1 for p in paths))])
 node0=outputs[-1]/'node00.log'
 lines=node0.read_text(errors='replace').splitlines() if node0.is_file() else []
 report['node0_end']=lines[-1][:180] if lines else ''
report['live_controllers']=0
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal() or int(p.name)==os.getpid():continue
 try:
  if os.readlink(p/'cwd')==str(case) and (p/'comm').read_text().strip().startswith('python'):report['live_controllers']+=1
 except OSError:pass
text=json.dumps(report,separators=(',',':'))
if len(text.encode())>=1700:
 for key in ('controller_tail','node_frames','node_errors','node_log_bytes','nodes'):report.pop(key,None)
 text=json.dumps(report,separators=(',',':'))
assert len(text.encode())<1800
print(text)
'''
    clients = {}
    try:
        client = connect_hosts(clients, (0,))[0]
        if options['segment'] == 'sync-upper-pilot-1':
            execution_probe = r'''import json,pathlib,subprocess
root=pathlib.Path('/tmp/mega-moe-ceab9981-sync-upper-bound/prepare_run-sync-upper-pilot-1')
report={'read_only':True,'capture_bytes':{name:(root/name).stat().st_size if (root/name).is_file() else None for name in ('stdout.json','stderr.log','execution.json')}}
if (root/'execution.json').is_file():report['remote_execution']=json.loads((root/'execution.json').read_text())
kernel=subprocess.run(['journalctl','-k','--since','10 minutes ago','--no-pager','-o','cat'],capture_output=True,text=True,timeout=10)
report['recent_oom_lines']=sum(any(word in line.lower() for word in ('oom-kill','out of memory','killed process')) for line in kernel.stdout.splitlines())
print(json.dumps(report,separators=(',',':')))
'''
            h_in, h_out, h_err = client.exec_command(shlex.join(['python3', '-c', execution_probe]), timeout=15)
            h_in.close()
            raw, errors = h_out.read(1200), h_err.read(1200)
            assert h_out.channel.recv_exit_status() == 0 and not errors
            print(json.dumps(json.loads(raw), separators=(',', ':')), flush=True)
        host_probe = r'''import json,pathlib,subprocess
root=pathlib.Path('/tmp/mega-moe-ceab9981-sentinel-deadline/prepare_run-deadline-candidate-1')
files={name:(root/name).stat().st_size if (root/name).is_file() else None for name in ('stdout.json','stderr.log')}
result=subprocess.run(['journalctl','-k','--since','2026-12-07 01:49:00 UTC','--until','2026-12-07 01:51:00 UTC','--no-pager','-o','cat'],capture_output=True,text=True,timeout=10)
oom=[line for line in result.stdout.splitlines() if 'oom-kill' in line.lower() or 'out of memory' in line.lower() or 'killed process' in line.lower()]
print(json.dumps({'host_read_only':True,'remote_capture_bytes':files,'kernel_log_query_exit':result.returncode,'oom_lines_in_execution_window':len(oom)},separators=(',',':')))
'''
        if options['segment'] == 'deadline-candidate-1':
            h_in, h_out, h_err = client.exec_command(shlex.join(['python3', '-c', host_probe]), timeout=15)
            h_in.close()
            h_raw, h_errors = h_out.read(1200), h_err.read(1200)
            assert h_out.channel.recv_exit_status() == 0 and not h_errors
            print(json.dumps(json.loads(h_raw), separators=(',', ':')), flush=True)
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
