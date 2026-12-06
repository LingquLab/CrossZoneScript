#!/usr/bin/env python3
"""只读恢复分段测试证据：保存的结果、断点与当前用例的短日志。"""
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
    assert options in (
        {'segment': 'resume-1', 'task': 'pod-combine-ab-resume', 'iteration': 1},
        {'segment': 'candidate-first-1', 'task': 'pod-combine-candidate-first', 'iteration': 1},
        {'segment': 'sentinel-candidate-1', 'task': 'pod-sentinel-candidate', 'iteration': 1},
        {'segment': 'sentinel-candidate-2', 'task': 'pod-sentinel-candidate', 'iteration': 2})
    namespace = 'combine-sentinel' if options['task'] == 'pod-sentinel-candidate' else 'combine-ab'
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    local = []
    paths = [Path.cwd() / 'runs' / options['task'] / str(options['iteration']) / 'execution/stdout.log',
             Path.cwd() / 'runs' / options['task'] / str(options['iteration']) / 'execution/execution.json',
             Path.cwd() / 'urma-bench' / namespace / ('run-' + options['segment']) / 'stdout.json']
    for path in paths:
        values = []
        if path.is_file():
            for line in path.read_text(errors='replace').splitlines():
                try:
                    values.append(json.loads(line))
                except ValueError:
                    pass
        local.append({'file': path.name, 'exists': path.is_file(), 'records': values[-4:]})
    print(json.dumps({'bridge_probe': 'OK', 'task': options['task'], 'read_only': True,
                      'npu_work_started': False, 'local': local}), flush=True)
    probe = r'''import json,os,pathlib,re
root=pathlib.Path('/deepep-test/megamoe-ep64-results')/('codex-ceab9981-'+NAMESPACE)
segment=root/('segment-run-'+SEGMENT)
report={'read_only':True,'npu_work_started':False,'segment_exists':segment.is_dir(),'saved':{}}
for name in ('result.json','checkpoint.json','active-case.json'):
 p=segment/name
 if p.is_file(): report['saved'][name]=json.loads(p.read_text())
active=report['saved'].get('active-case.json',{})
case=pathlib.Path(active['folder']) if active else root/('candidate-timer0-bs32-'+SEGMENT)
assert case.parent==root
files=[case/'controller.log',*sorted(case.glob('megamoe_ep64_timer*/node[0-9][0-9].log'))]
logs=[]
for p in files:
 if not p.is_file():continue
 lines=p.read_text(errors='replace').splitlines()
 tail=[x[:600] for x in lines[-9:] if not re.search(r'password|passwd|token=|secret|proxy|authorization',x,re.I)]
 logs.append({'name':p.name,'bytes':p.stat().st_size,'tail':tail})
report['logs']=logs
report['outputs']=[{'name':p.name,'config':(p/'config.json').is_file(),'code_sync':(p/'code_sync.json').is_file(),
 'node_logs':len(list(p.glob('node[0-9][0-9].log'))),
 'rank_profiles':len(list(p.glob('node*/case*/rank*_msprof.csv')))} for p in case.glob('megamoe_ep64_timer*') if p.is_dir()]
report['completed_cases']=[json.loads(p.read_text()) for p in sorted(root.glob('*-'+SEGMENT+'/verified.json'))]
report['waiting_for_resource']=not report['outputs'] and (case/'controller.log').is_file() and 'RESOURCE_BUSY_WAIT:' in (case/'controller.log').read_text(errors='replace')
controllers=0
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal() or int(p.name)==os.getpid():continue
 try:
  cwd=pathlib.Path(os.readlink(p/'cwd'))
  if cwd.parent==root and cwd.name.endswith('-'+SEGMENT) and (p/'comm').read_text().strip().startswith('python'):
   controllers+=1
 except OSError:pass
report['live_segment_controller_count']=controllers
print(json.dumps(report))
'''
    probe = 'SEGMENT=' + repr(options['segment']) + '\nNAMESPACE=' + repr(namespace) + '\n' + probe
    clients = {}
    try:
        client = connect_hosts(clients, (0,))[0]
        stdin, out, err = client.exec_command(shlex.join([
            'timeout', '-k', '3', '40', 'docker', 'exec', 'deepep_test', '/usr/bin/python3', '-c', probe]), timeout=50)
        stdin.close()
        raw, errors = out.read(30001), err.read(4097)
        assert out.channel.recv_exit_status() == 0 and not errors and len(raw) <= 30000
        report = json.loads(raw)
        report['local'] = local
        print(json.dumps(report), flush=True)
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
