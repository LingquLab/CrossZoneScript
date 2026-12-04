"""八机安装已构建后端并检查导入；不运行设备测试。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys

from ep64_preflight import HOSTS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数 JSON，可配置 resume_occupancy、wait_occupancy')
    parser.add_argument('--resume-occupancy', action='store_true', help='仅恢复已证实停在占用检查前的 172；默认关闭')
    parser.add_argument('--wait-occupancy', type=int, default=0, choices=(0, 120), help='等待空闲秒数，默认 0')
    args = parser.parse_args()
    if args.args_file:
        config = json.loads(args.args_file.read_text(encoding='utf-8'))
        assert not set(config) - {'resume_occupancy', 'wait_occupancy'}
        args.resume_occupancy = config.get('resume_occupancy', args.resume_occupancy)
        args.wait_occupancy = config.get('wait_occupancy', args.wait_occupancy)
    assert type(args.resume_occupancy) is bool and args.wait_occupancy in (0, 120)
    hosts = ['141.61.54.172'] if args.resume_occupancy else HOSTS
    base, scripts = Path.cwd(), Path(__file__).resolve().parent
    context = json.loads((base / 'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key = next(p for p in (Path(context['private_key_path']).parent / 'npass_id_rsa',
                          base / 'npass_id_rsa', Path.home() / '.ssh/npass_id_rsa',
                          Path.home() / 'npass_id_rsa') if p.is_file())
    env = dict(os.environ)
    env['PATH'] = str(Path(context['ssh']).parent) + os.pathsep + env.get('PATH', '')
    common = ('RESUME_OCCUPANCY=' + repr(args.resume_occupancy) + '\nWAIT_OCCUPANCY=' + repr(args.wait_occupancy)
        + '\nHOSTS=' + repr(HOSTS) + '\nSTATUS_SOURCE=' + repr(
        (scripts / 'diagnostics/check_npu_status.py').read_text(encoding='utf-8')) + '\n')
    source = (scripts / 'ep64_runtime_prepare_remote.py').read_text(encoding='utf-8')
    def prepare(host):
        path = base / ('ep64-runtime-prepare-' + host + '.log')
        with path.open('wb') as log:
            try:
                p = subprocess.run([context['ssh'], '-T', '-i', str(key), '-o', 'IdentitiesOnly=yes',
                    '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12', '-o', 'StrictHostKeyChecking=accept-new',
                    'root@' + host, 'python3 -B -'], env=env,
                    input=(common + 'HOST=' + repr(host) + '\n' + source).encode(),
                    stdout=subprocess.PIPE, stderr=log, timeout=480)
                log.write(p.stdout)
                return dict(host=host, ssh_exit_code=p.returncode, **json.loads(p.stdout))
            except (ValueError, subprocess.TimeoutExpired) as error:
                return dict(host=host, status='failed', failed_stage='transport', error_type=type(error).__name__)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(prepare, hosts))
    passed = all(r['status'] == 'passed' and r.get('ssh_exit_code') == 0 for r in rows)
    report = dict(phase='ep64_runtime_prepare', status='passed' if passed else 'failed',
                  hosts=rows, npu_tests_run=False)
    report_name = 'ep64-runtime-recover172-results.json' if args.resume_occupancy else 'ep64-runtime-prepare-results.json'
    (base / report_name).write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report), file=sys.stdout if passed else sys.stderr)
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
