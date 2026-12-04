"""从已验证可互相 SSH 的180协调八机 BF16 EP64 identity，最多运行约25分钟。"""
import argparse
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys

from ep64_preflight import HOSTS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数 JSON，可配置 resume_preflight、wait_occupancy')
    parser.add_argument('--resume-preflight', action='store_true', help='仅恢复已证实未启动测试的前置检查；默认关闭')
    parser.add_argument('--wait-occupancy', type=int, default=0, choices=(0, 120), help='等待全卡空闲秒数，默认 0')
    args = parser.parse_args()
    if args.args_file:
        config = json.loads(args.args_file.read_text(encoding='utf-8'))
        assert not set(config) - {'resume_preflight', 'wait_occupancy'}
        args.resume_preflight = config.get('resume_preflight', args.resume_preflight)
        args.wait_occupancy = config.get('wait_occupancy', args.wait_occupancy)
    assert type(args.resume_preflight) is bool and args.wait_occupancy in (0, 120)
    base, scripts = Path.cwd(), Path(__file__).resolve().parent
    saved = base / 'ep64-identity-run-results.json'
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    if saved.exists():
        assert args.resume_preflight, 'prior_test_requires_inspection'
        prior = json.loads(saved.read_text(encoding='utf-8'))
        assert prior['failed_stage'] == 'preflight' and prior['tests_started'] is False
        assert not prior.get('launch_attempted') and not prior.get('controller_pid')
        saved.rename(base / ('ep64-identity-run-previous-' + stamp + '.json'))
    context = json.loads((base / 'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    key = next(p for p in (Path(context['private_key_path']).parent / 'npass_id_rsa', base / 'npass_id_rsa',
                          Path.home() / '.ssh/npass_id_rsa', Path.home() / 'npass_id_rsa') if p.is_file())
    source = ('RESUME_PREFLIGHT=' + repr(args.resume_preflight) + '\nWAIT_OCCUPANCY=' + repr(args.wait_occupancy)
        + '\nHOSTS=' + repr(HOSTS) + '\nSTATUS_SOURCE=' + repr(
        (scripts / 'diagnostics/check_npu_status.py').read_text(encoding='utf-8')) + '\n' +
        (scripts / 'ep64_identity_run_remote.py').read_text(encoding='utf-8'))
    env = dict(os.environ)
    env['PATH'] = str(Path(context['ssh']).parent) + os.pathsep + env.get('PATH', '')
    with (base / ('ep64-identity-run-transport-' + stamp + '.log')).open('xb') as log:
        p = subprocess.run([context['ssh'], '-T', '-i', str(key), '-o', 'IdentitiesOnly=yes',
            '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15', 'root@' + HOSTS[0],
            '/home/anaconda3/envs/arc-vexa/bin/python -B -'], input=source.encode(),
            stdout=subprocess.PIPE, stderr=log, env=env, timeout=1690)
        log.write(p.stdout)
    assert p.stdout, 'missing_remote_receipt_read_transport_log_no_replay'
    report = json.loads(p.stdout)
    (base / 'ep64-identity-run-results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    if p.returncode == 0 and report['status'] == 'passed':
        print(json.dumps(report))
        return 0
    compact = {k: report[k] for k in ('status', 'failed_stage', 'error_type', 'reason', 'tests_started',
        'summary', 'log', 'ranks_reported', 'ranks_passed', 'correctness_passed', 'cleanup_completed',
        'all_64_devices_idle_after', 'error_excerpt') if k in report}
    if not report['tests_started']:
        compact['preflight'] = [{k: r[k] for k in ('host', 'inspection_complete', 'safe_to_use',
            'runtime_ready', 'jit_toolkit_ready') if k in r} for r in report.get('preflight', [])]
    text = json.dumps(compact)
    assert len(text.encode()) <= 2900, 'read_saved_identity_report_with_smaller_output'
    print(text, file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
