"""只读取已失败 EP64 运行的接口错误与占用进程，不重跑、不清理。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import re
import subprocess

from ep64_preflight import HOSTS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数 JSON，必须为空对象')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    base, scripts = Path.cwd(), Path(__file__).resolve().parent
    prior = json.loads((base / 'ep64-identity-run-results.json').read_text(encoding='utf-8'))
    assert prior['tests_started'] is True and prior['status'] == 'failed'
    run_id = Path(prior['summary']).parent.name
    assert re.fullmatch(r'20261204T\d{6}Z-[0-9a-f]{8}', run_id)
    context = json.loads((base / 'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key = next(p for p in (Path(context['private_key_path']).parent / 'npass_id_rsa', base / 'npass_id_rsa',
                          Path.home() / '.ssh/npass_id_rsa', Path.home() / 'npass_id_rsa') if p.is_file())
    common = ('RUN_ID=' + repr(run_id) + '\nSUMMARY=' + repr(prior['summary']) + '\nSTATUS_SOURCE=' + repr(
        (scripts / 'diagnostics/check_npu_status.py').read_text(encoding='utf-8')) + '\n')
    source = (scripts / 'ep64_identity_diagnose_remote.py').read_text(encoding='utf-8')
    env = dict(os.environ)
    env['PATH'] = str(Path(context['ssh']).parent) + os.pathsep + env.get('PATH', '')
    def inspect(item):
        node, host = item
        with (base / ('ep64-identity-diagnose-' + host + '.log')).open('wb') as log:
            p = subprocess.run([context['ssh'], '-T', '-i', str(key), '-o', 'IdentitiesOnly=yes',
                '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12', 'root@' + host, 'python3 -B -'],
                input=(common + 'NODE=' + repr(node) + '\n' + source).encode(), env=env,
                stdout=subprocess.PIPE, stderr=log, timeout=150)
            log.write(p.stdout)
        assert p.returncode == 0 and p.stdout, 'diagnostic_failed_' + host
        return dict(host=host, **json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hosts = list(pool.map(inspect, enumerate(HOSTS)))
    report = dict(inspection_complete=True, read_only=True, run_id=run_id, hosts=hosts,
                  all_64_devices_idle_now=all(h['safe_to_use'] for h in hosts), tests_restarted=False)
    encoded = json.dumps(report)
    assert len(encoded.encode()) <= 48000
    (base / 'ep64-identity-diagnosis.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(encoded)


if __name__ == '__main__':
    main()
