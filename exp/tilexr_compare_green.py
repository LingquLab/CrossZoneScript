"""从绿区 Windows 入口部署固定对比提交；认证信息只在当前绿区上下文使用。"""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import signal
import shutil
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, required=True, help='包含 action、固定 commit 及可选 reuse 的 JSON，无默认值')
    args = parser.parse_args()
    options = json.loads(args.args_file.read_text(encoding='utf-8'))
    assert isinstance(options, dict) and {'action', 'commit'} <= set(options), 'missing_action_or_commit'
    assert options['action'] in ('prepare', 'repair-prepare-clone', 'inspect-prepare', 'inspect-single-host', 'inspect-two-host', 'single-host', 'two-host', 'eight-host',
                                 'status-single-host', 'status-two-host', 'status-eight-host'), 'invalid_stage_action'
    allowed = {'action', 'commit'} if options['action'] in ('prepare', 'repair-prepare-clone', 'inspect-prepare') else {'action', 'commit', 'reuse'}
    assert set(options) <= allowed, 'invalid_stage_fields'
    assert isinstance(options.get('reuse', False), bool), 'reuse_must_be_boolean'
    assert isinstance(options['commit'], str) and re.fullmatch(r'[0-9a-f]{40}', options['commit']), 'invalid_commit'
    base = Path.cwd()
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    folder = base / 'run/scripts'
    folder.mkdir(parents=True, exist_ok=True)
    prefix = 'tilexr-' + options['action'] + '-' + options['commit'][:12]
    dated = folder / (prefix + '_' + stamp + '.log')
    final = folder / (prefix + '_final.log')
    report = dict(status='failed', phase='tilexr_compare_' + options['action'], commit=options['commit'],
                  npu_tests_run=False, device_jit_validated=False, blue_hosts_used=False)
    process = None

    def interrupted(signum, frame):
        raise InterruptedError('green_prepare_signal_' + str(signum))

    old_handlers = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGINT, signal.SIGTERM)}
    with dated.open('xb') as log:
        try:
            context_path = base / 'arcvexa-green-deploy-context.json'
            context = json.loads(context_path.read_text(encoding='utf-8')) if context_path.is_file() else {}
            ssh = context.get('ssh') or shutil.which('ssh')
            assert ssh is not None, 'missing_preexisting_ssh_client'
            key_parent = Path(context['private_key_path']).parent if context.get('private_key_path') else Path.home() / '.ssh'
            key = next((path for path in (key_parent / 'npass_id_rsa',
                base / 'npass_id_rsa', Path.home() / '.ssh/npass_id_rsa', Path.home() / 'npass_id_rsa')
                if path.is_file()), None)
            assert key is not None, 'missing_preexisting_ssh_key'
            env = dict(os.environ)
            env['PATH'] = str(Path(ssh).parent) + os.pathsep + env.get('PATH', '')
            scripts = Path(__file__).resolve().parent
            prefix_source = 'OPTIONS=' + repr(options) + '\n'
            if options['action'] in ('prepare', 'repair-prepare-clone'):
                filename, timeout = 'tilexr_compare_prepare_remote.py', 2100
            elif options['action'] == 'inspect-prepare':
                filename, timeout = 'tilexr_compare_inspect_remote.py', 120
            elif options['action'] in ('inspect-single-host', 'inspect-two-host'):
                filename, timeout = 'tilexr_compare_stage_inspect_remote.py', 120
            else:
                filename = 'tilexr_compare_stage_remote.py'
                timeout = 240 if options['action'].startswith('status-') else 2400
                for name, path in [('NODE_SOURCE', scripts / 'tilexr_compare_stage_node.py'),
                    ('OCCUPANT_SOURCE', scripts / 'inspect_occupants_node.py'),
                    ('STATUS_SOURCE', scripts.parent / 'arcvexa/diagnostics/check_npu_status.py')]:
                    prefix_source += name + '=' + repr(path.read_text(encoding='utf-8')) + '\n'
            source = prefix_source.encode() + (scripts / filename).read_bytes()
            process = subprocess.Popen([ssh, '-i', str(key), '-o', 'IdentitiesOnly=yes',
                '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12', '-o', 'StrictHostKeyChecking=accept-new',
                'root@141.61.54.180', 'python3 -B -'], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=log, env=env)
            output, _ = process.communicate(input=source, timeout=timeout)
            log.write(output)
            assert len(output) <= 32768, 'unexpected_remote_output_size'
            remote = json.loads(output)
            assert remote.get('commit') == options['commit'], 'remote_commit_mismatch'
            report.update(remote, host='141.61.54.180', ssh_exit_code=process.returncode)
            if process.returncode != 0:
                report['status'] = 'failed'
        except BaseException as exc:
            report.update(status='failed', error_type=type(exc).__name__,
                          reason=str(exc)[:120] if isinstance(exc, AssertionError) else 'read_saved_green_prepare_log')
            if process is not None and process.poll() is None:
                report['remote_completion_unconfirmed'] = True
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], stdout=log, stderr=log, timeout=20)
                else:
                    process.terminate()
                try:
                    process.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate(timeout=10)
        finally:
            for sig, previous in old_handlers.items():
                signal.signal(sig, previous)
    final.write_bytes(dated.read_bytes())
    (folder / (prefix + '-result.json')).write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    raise SystemExit(0 if report['status'] == 'passed' and report.get('ssh_exit_code') == 0 else 1)


if __name__ == '__main__':
    main()
