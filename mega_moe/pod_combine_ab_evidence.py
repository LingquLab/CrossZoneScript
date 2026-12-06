#!/usr/bin/env python3
"""只读定位首次 A/B 启动失败，不重放已启动用例。"""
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
    assert set(options) == {'case'}
    assert options['case'] in ('base-timer0-bs32', 'base-timer0-bs32-bs32-v2',
                               'candidate-timer0-bs32-bs32-v2', 'base-timer0-bs32-bs32-v4',
                               'candidate-timer0-bs32-bs32-v4')
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    logging.disable(logging.CRITICAL)
    probe = r'''import ast,json,pathlib,re
root=pathlib.Path('/deepep-test/megamoe-ep64-results/codex-ceab9981-combine-ab')/CASE_NAME
reports=[]
for p in [root/'controller.log',*sorted(root.glob('megamoe_ep64_timer*/node*.log'))]:
 if not p.is_file(): continue
 text=p.read_text(errors='replace'); lines=text.splitlines()
 selected=[line[:700] for line in lines[-9:] if not re.search(r'password|passwd|token=|secret|proxy|authorization',line,re.I)]
 reports.append({'name':p.name,'bytes':p.stat().st_size,'tail':selected})
wrapper=pathlib.Path('/opt/deepgemm-ep64/bin/python3').read_text()
flags=sorted({x.value for x in ast.walk(ast.parse(wrapper)) if isinstance(x,ast.Constant) and isinstance(x.value,str) and x.value.startswith('--') and len(x.value)<70})
outputs=[]
for p in sorted(root.glob('megamoe_ep64_timer*')):
 outputs.append({'path':str(p),'config':(p/'config.json').is_file(),'code_sync':(p/'code_sync.json').is_file(),
 'profiles':len(list(p.glob('node*/case*/rank*_msprof.csv'))),
 'node_logs':len(list(p.glob('node*.log')))})
print(json.dumps({'read_only':True,'npu_work_started':False,'logs':reports,'outputs':outputs,'deployment_option_literals':flags}))
'''
    probe = 'CASE_NAME=' + repr(options['case']) + '\n' + probe
    command = shlex.join(['timeout', '-k', '3', '40', 'docker', 'exec', 'deepep_test',
                          '/usr/bin/python3', '-c', probe])
    clients = {}
    try:
        client = connect_hosts(clients, (0,))[0]
        stdin, out, err = client.exec_command(command, timeout=50)
        stdin.close()
        raw, errors = out.read(24001), err.read(4097)
        assert out.channel.recv_exit_status() == 0 and not errors and len(raw) <= 24000
        report = json.loads(raw)
        if options['case'].endswith(('bs32-v2', 'bs32-v4')):
            segment = options['case'].split('-')[-1]
            root = Path.cwd() / 'urma-bench/combine-ab' / ('run-bs32-' + segment)
            for name in ('stdout.json', 'release.json'):
                path = root / name
                if path.is_file():
                    report['saved_' + name] = json.loads(path.read_text())
            if segment == 'v4':
                path = Path.cwd() / 'runs/pod-combine-ab-bs32/4/execution/stdout.log'
                records = []
                if path.is_file():
                    for line in path.read_text(errors='replace').splitlines():
                        try:
                            records.append(json.loads(line))
                        except ValueError:
                            pass
                report['saved_execution_records'] = records[-4:]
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
