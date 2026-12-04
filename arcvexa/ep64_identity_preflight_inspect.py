"""只读查看启动前每卡状态；仅在状态未知时对180比较两种解释器的探测结果。"""
import argparse
import json
import os
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数 JSON，必须为空对象')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    base = Path.cwd()
    previous = json.loads((base / 'ep64-identity-run-results.json').read_text(encoding='utf-8'))
    assert previous['failed_stage'] == 'preflight' and previous['tests_started'] is False
    hosts = [dict(host=r['host'], devices=r.get('devices', []), safe_to_use=r.get('safe_to_use'))
             for r in previous['preflight']]
    result = dict(inspection_complete=True, read_only=True, tests_started=False, hosts=hosts)
    if any(d['state'] == 'unknown' for r in hosts for d in r['devices']):
        context = json.loads((base / 'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
        key = next(p for p in (Path(context['private_key_path']).parent / 'npass_id_rsa',
                              base / 'npass_id_rsa', Path.home() / '.ssh/npass_id_rsa',
                              Path.home() / 'npass_id_rsa') if p.is_file())
        source = (Path(__file__).parent / 'diagnostics/check_npu_status.py').read_text(encoding='utf-8')
        code = 'SOURCE=' + repr(source) + '\n' + REMOTE
        env = dict(os.environ)
        env['PATH'] = str(Path(context['ssh']).parent) + os.pathsep + env.get('PATH', '')
        with (base / 'ep64-identity-preflight-inspect.log').open('wb') as log:
            p = subprocess.run([context['ssh'], '-T', '-i', str(key), '-o', 'IdentitiesOnly=yes',
                '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@141.61.54.180', 'python3 -B -'],
                input=code.encode(), stdout=subprocess.PIPE, stderr=log, env=env, timeout=140)
            log.write(p.stdout)
        assert p.returncode == 0 and p.stdout, 'read_only_probe_comparison_failed'
        result['probe_comparison_180'] = json.loads(p.stdout)
    print(json.dumps(result))


REMOTE = r'''
import json,subprocess
inventory=dict(version=1,defaults=dict(devices=[0],probe_timeout_seconds=12),environments=[dict(name='ep64-local',ssh='local')])
rows=[]
for python in ('/usr/bin/python3','/home/anaconda3/envs/arc-vexa/bin/python'):
    p=subprocess.run([python,'-B','-c',SOURCE,'-'],input=json.dumps(inventory).encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
    report=json.loads(p.stdout)
    rows.append(dict(python=python,exit_code=p.returncode,status=report.get('status'),environments=report.get('environments')))
print(json.dumps(rows))
'''


if __name__ == '__main__':
    main()
