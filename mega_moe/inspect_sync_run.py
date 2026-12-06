#!/usr/bin/env python3
"""只读恢复分段测试证据：保存的结果、断点与当前用例的短日志。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import connect
from pod_ep64_status import probe as probe_occupancy


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    assert options in ({'segment': 'bs256-timer0-ab', 'task': 'combine-sync-ab-run-bs256', 'iteration': 1},
                       {'segment': 'bs256-timer1-ab', 'task': 'combine-sync-ab-trace-bs256', 'iteration': 1},
                       {'segment': 'aic-wait-candidate-all-bs-1', 'task': 'aic-wait-all-bs', 'iteration': 3},
                       {'segment': 'matched-cleanup-all-bs-1', 'task': 'matched-cleanup-all-bs', 'iteration': 1})
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    local = []
    paths = [Path.cwd() / 'runs' / options['task'] / str(options['iteration']) / 'execution/stdout.log',
             Path.cwd() / 'urma-bench/combine-ab' / ('run-' + options['segment']) / 'stdout.json']
    for path in paths:
        values = []
        if path.is_file():
            for line in path.read_text(errors='replace').splitlines():
                try:
                    values.append(json.loads(line))
                except ValueError:
                    pass
        local.append({'file': path.name, 'exists': path.is_file(), 'records': values[-4:]})
    errors = Path.cwd() / 'urma-bench/combine-ab' / ('run-' + options['segment']) / 'stderr.log'
    local.append({'file': 'stderr.log', 'bytes': errors.stat().st_size if errors.is_file() else None})
    probe = r'''import json,pathlib,re,subprocess,os
root=pathlib.Path('/deepep-test/megamoe-ep64-results')/ROOT_NAME
segment=root/('segment-run-'+SEGMENT)
report={'read_only':True,'new_npu_work_started':False,'segment_exists':segment.is_dir(),'saved':{}}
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
 first_errors=[x[:600] for x in lines if re.search(r'Error|exception|RESOURCE_BUSY|timed out',x,re.I)
  and not re.search(r'password|passwd|token=|secret|proxy|authorization',x,re.I)][:3]
 logs.append({'name':p.name,'bytes':p.stat().st_size,'first_errors':first_errors,'tail':tail})
report['logs']=logs
report['outputs']=[{'name':p.name,'config':(p/'config.json').is_file(),'code_sync':(p/'code_sync.json').is_file(),
 'node_logs':len(list(p.glob('node[0-9][0-9].log'))),
 'rank_profiles':len(list(p.glob('node*/case*/rank*_msprof.csv'))),
 'timer_csv_files':len(list(p.glob('node*/case*/rank*.csv'))),
 'timer_summary_exists':(p/'timer_summary.json').is_file()} for p in case.glob('megamoe_ep64_timer*') if p.is_dir()]
report['completed_cases']=[json.loads(p.read_text()) for p in sorted(root.glob('*-'+SEGMENT+'/verified.json'))]
report['waiting_for_resource']=not report['outputs'] and (case/'controller.log').is_file() and 'RESOURCE_BUSY_WAIT:' in (case/'controller.log').read_text(errors='replace')
proc=subprocess.run(['ps','-eo','pid,args'],capture_output=True,text=True,timeout=10)
assert proc.returncode==0
report['task_process_count']=sum('e1cbe846' in line and 'python3 -c' not in line and 'docker exec' not in line for line in proc.stdout.splitlines())
print(json.dumps(report))
'''
    root_name = {
        'aic-wait-all-bs': 'codex-e1cbe846-aic-wait-ab',
        'matched-cleanup-all-bs': 'codex-e1cbe846-matched-cleanup-ab',
    }.get(options['task'], 'codex-e1cbe846-combine-ab')
    probe = 'ROOT_NAME=' + repr(root_name) + '\nSEGMENT=' + repr(options['segment']) + '\n' + probe
    clients = {}
    try:
        client = connect(0)
        clients[0] = client
        stdin, out, err = client.exec_command(shlex.join([
            'timeout', '-k', '3', '40', 'docker', 'exec', 'deepep_test', '/usr/bin/python3', '-c', probe]), timeout=50)
        stdin.close()
        raw, errors = out.read(30001), err.read(4097)
        assert out.channel.recv_exit_status() == 0 and not errors and len(raw) <= 30000
        report = json.loads(raw)
        report['local'] = local
        if options['task'] in ('aic-wait-all-bs', 'matched-cleanup-all-bs'):
            with ThreadPoolExecutor(max_workers=8) as pool:
                report['occupancy'] = list(pool.map(probe_occupancy, range(8)))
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
